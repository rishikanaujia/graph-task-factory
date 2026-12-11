"""Measure what a Relate store costs as it grows: disk, build time, open time, memory.

The graph design indexes the distinct values of lookup-like columns, and Relate
holds a whole store in memory while it is open. How many values a store can
hold decides the caps on value indexing (docs/DESIGN.md, open question 6), so
this builds synthetic stores shaped like the design's graph,

    (:Column)-[:HAS_VALUE {stored, rows}]->(:Value {text})

and measures each in a fresh process. Not part of the engine or its tests.

    uv run python dev_tools/measure_store.py 100000 500000
"""

from __future__ import annotations

import json
import random
import resource
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import relate

COLUMNS = 200
BATCH = 5000
WORDS = (
    "north",
    "south",
    "east",
    "west",
    "central",
    "upper",
    "lower",
    "new",
    "old",
    "great",
    "little",
    "saint",
    "port",
    "mount",
    "lake",
    "river",
    "science",
    "engineering",
    "history",
    "physics",
    "chemistry",
    "biology",
    "economics",
    "management",
    "design",
    "music",
)


def peak_rss_mb() -> float:
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # macOS reports bytes, Linux kilobytes.
    return peak / (1024 * 1024) if sys.platform == "darwin" else peak / 1024


def build(path: Path, values: int) -> dict[str, float]:
    rng = random.Random(7)  # noqa: S311 - reproducible test data, not a secret
    conn = relate.connect(str(path))
    conn.execute("CREATE CONSTRAINT column_key IF NOT EXISTS FOR (c:Column) REQUIRE c.key IS UNIQUE")
    conn.execute("CREATE CONSTRAINT value_text IF NOT EXISTS FOR (v:Value) REQUIRE v.text IS UNIQUE")
    conn.execute("UNWIND range(0, $n - 1) AS i CREATE (:Column {key: 'c' + toString(i)})", {"n": COLUMNS})
    started, edges = time.monotonic(), 0
    for start in range(0, values, BATCH):
        rows = []
        for i in range(start, min(start + BATCH, values)):
            text = f"{rng.choice(WORDS)} {rng.choice(WORDS)} {i}"
            # Most values live in one column; some are shared, as real ones are.
            cols = rng.sample(range(COLUMNS), 1 if rng.random() < 0.8 else 3)
            rows.append({"text": text, "cols": [f"c{c}" for c in cols], "stored": text.title(), "rows": i % 97 + 1})
            edges += len(cols)
        conn.execute(
            "UNWIND $rows AS r CREATE (v:Value {text: r.text}) WITH v, r UNWIND r.cols AS k "
            "MATCH (c:Column {key: k}) CREATE (c)-[:HAS_VALUE {stored: r.stored, rows: r.rows}]->(v)",
            {"rows": rows},
        )
    seconds = time.monotonic() - started
    conn.close()
    disk = sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
    return {
        "values": values,
        "edges": edges,
        "build_seconds": round(seconds, 2),
        "disk_mb": round(disk / 1e6, 1),
    }


def probe(path: str) -> None:
    """Run in a fresh process: open read-only, look things up, report time and peak memory."""
    before = peak_rss_mb()
    started = time.monotonic()
    conn = relate.connect(path, read_only=True)
    count = conn.execute("MATCH (v:Value) RETURN count(v) AS n").fetchall()[0]["n"]
    open_seconds = time.monotonic() - started
    started = time.monotonic()
    for i in range(200):
        conn.execute(
            "MATCH (v:Value {text: $t})<-[h:HAS_VALUE]-(c:Column) RETURN c.key, h.stored", {"t": f"x {i}"}
        ).fetchall()
    lookup_ms = (time.monotonic() - started) / 200 * 1000
    started = time.monotonic()
    shared = conn.execute(
        "MATCH (a:Column {key: 'c1'})-[:HAS_VALUE]->(v)<-[:HAS_VALUE]-(b:Column) RETURN b.key AS k, count(v) AS n"
    ).fetchall()
    overlap_ms = (time.monotonic() - started) * 1000
    conn.close()
    print(
        json.dumps(
            {
                "count": count,
                "open_seconds": round(open_seconds, 2),
                "lookup_ms": round(lookup_ms, 3),
                "overlap_ms": round(overlap_ms, 1),
                "columns_sharing_values_with_c1": len(shared),
                "memory_mb": round(peak_rss_mb() - before, 1),
            }
        )
    )


def main() -> None:
    if len(sys.argv) == 3 and sys.argv[1] == "--probe":
        probe(sys.argv[2])
        return
    sizes = [int(a) for a in sys.argv[1:]] or [100_000]
    print(f"relate {relate.__version__}, python {sys.version.split()[0]}, {sys.platform}")
    for n in sizes:
        work = Path(tempfile.mkdtemp(prefix="gtf-measure-"))
        try:
            result = build(work / "store", n)
            out = subprocess.run(  # noqa: S603 - this script, run again with fixed arguments
                [sys.executable, __file__, "--probe", str(work / "store")],
                capture_output=True,
                text=True,
                check=True,
                timeout=1800,
            ).stdout
            result.update(json.loads(out))
            result["memory_bytes_per_value"] = round(result["memory_mb"] * 1e6 / n)
            result["disk_bytes_per_value"] = round(result["disk_mb"] * 1e6 / n)
            print(json.dumps(result))
        finally:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
