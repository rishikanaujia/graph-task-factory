"""Stage 6, package: write each accepted task as a folder with its evidence, and a report of the run.

What is validated is what is packaged: the SQL written to a package is the SQL
the checks ran, and the expected result is the rows that SQL returned, in the
form results are compared in. Nothing a model said about the result is kept.

Only accepted tasks become packages. Rejected, ambiguous, unsolved and unwritten tasks are
in the report, each with its attempts and the reason, and are never exported.
"""

from __future__ import annotations

import json
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from graph_task_factory.engine.compare import normalise
from graph_task_factory.engine.graph.store import GraphStore
from graph_task_factory.engine.pipeline import RunResult, TaskOutcome
from graph_task_factory.utils import task_package
from graph_task_factory.utils.task_package import Check, TableState, TaskPackage


@dataclass(frozen=True)
class RunInfo:
    """What a run's packages and report say about where they came from."""

    run_id: str
    source: dict[str, Any]
    seed: int
    wanted: int


@dataclass(frozen=True)
class RunModels:
    """The model behind each role of a run, as a package records them: "provider model"."""

    designer: str
    author: str
    solver: str
    # What the solver was shown beside the question.
    solver_shown: str

    @classmethod
    def of(cls, result: RunResult) -> RunModels:
        return cls(
            designer=f"{result.proposed.provider} {result.proposed.model}",
            author=f"{result.author_provider} {result.author_model}",
            solver=f"{result.solver_provider} {result.solver_model}",
            solver_shown=result.solver_kind,
        )


def new_run_id() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def _attempts(outcome: TaskOutcome) -> list[dict[str, Any]]:
    return [
        {
            "question": a.draft.question if a.draft else None,
            "sql": a.draft.sql if a.draft else None,
            "error": a.error,
            "refused_by": next((c.name for c in a.checks if not c.passed), ""),
            "reason": next((c.detail for c in a.checks if not c.passed), ""),
        }
        for a in outcome.attempts
    ]


def build_package(
    number: int, outcome: TaskOutcome, models: RunModels, info: RunInfo, store: GraphStore
) -> TaskPackage:
    """An accepted task as a package. The tables' states are read from the graph's snapshot.

    It needs the task and the models that made it, not the whole run, so that
    a task can be packaged the moment it is accepted.
    """
    draft, outline = outcome.draft, outcome.proposal.outline
    if not outcome.accepted or draft is None or outcome.result is None:
        raise ValueError("Only an accepted task can be packaged")
    snapshot = {t["name"]: t for t in store.snapshot_tables()}
    checks = outcome.attempts[-1].checks
    return TaskPackage(
        id=f"{info.run_id}-{number:03d}",
        title=outcome.proposal.title,
        question=draft.question,
        sql=draft.sql,
        dialect=info.source["database_type"],
        shape=outline.shape.value,
        tables=tuple(
            TableState(
                name=name,
                rows=snapshot.get(name, {}).get("rows"),
                checksum=snapshot.get(name, {}).get("checksum"),
                signature=snapshot.get(name, {}).get("signature"),
            )
            for name in outline.tables
        ),
        snapshot=info.source.get("snapshot") or "",
        facets=outline.facets.model_dump(mode="json"),
        columns=outcome.result.columns,
        rows=tuple(tuple(normalise(v) for v in row) for row in outcome.result.rows),
        checks=tuple(Check(**c.model_dump(mode="json")) for c in checks),
        advisory=tuple(Check(**c.model_dump(mode="json")) for c in outcome.advisory),
        attempts=tuple(_attempts(outcome)),
        provenance={
            "origin": "generated",
            "run": info.run_id,
            "database": info.source["database"],
            "intent": outcome.proposal.intent,
            "signature": outline.signature,
            "designer": models.designer,
            "author": models.author,
            "solver": models.solver,
            "solver_shown": models.solver_shown,
        },
        outline=outline.model_dump(mode="json"),
    )


def report(result: RunResult, info: RunInfo, packaged: dict[int, str]) -> dict[str, Any]:
    """The run as data. `packaged` maps a task's place in the run to its package folder."""
    accepted = result.accepted
    reasons = Counter(t.failed_check for t in result.with_status("rejected by the checks"))
    tables = sorted({name for t in accepted for name in t.proposal.outline.tables})
    tasks = []
    for place, t in enumerate(result.tasks, 1):
        draft = t.draft
        last = t.attempts[-1] if t.attempts else None
        tasks.append(
            {
                "place": place,
                "title": t.proposal.title,
                "status": t.status,
                "package": packaged.get(place),
                "shape": t.proposal.outline.shape.value,
                "difficulty": t.proposal.outline.facets.difficulty,
                "question": draft.question if draft else None,
                "failed_check": t.failed_check,
                "reason": (
                    last.checks[-1].detail if last and last.checks and not t.accepted else (last.error if last else "")
                ),
                "attempts": _attempts(t),
                "outline": t.proposal.outline.describe(),
                # The solver runs, for a task that reached solver agreement and failed it.
                "solver_runs": last.checks[-1].data.get("runs", []) if last and last.checks and not t.accepted else [],
            }
        )
    return {
        "run": info.run_id,
        "source": info.source,
        "seed": info.seed,
        "wanted": info.wanted,
        "designer": {"provider": result.proposed.provider, "model": result.proposed.model},
        "author": {"provider": result.author_provider, "model": result.author_model},
        "solver": {"provider": result.solver_provider, "model": result.solver_model, "shown": result.solver_kind},
        # Said in the report itself, so nobody reads "accepted" as more than it is.
        "note": "Accepted means every check passed, the last being that solver runs given only the question "
        "returned the reference result. That is evidence the question means the SQL, not proof. "
        "A person's review comes next.",
        "outlines_drawn": len(result.proposed.drawn.outlines),
        "duplicates_dropped": result.proposed.drawn.duplicates,
        "refused_by_designer": len(result.proposed.refused),
        # Outlines whose own query, tried against the database, returned nothing or held a condition that changed
        # nothing; never shown to a model (docs/product/R17.md).
        "dropped_when_tried": len(result.proposed.dropped),
        "proposed": len(result.proposed.proposals),
        "attempted": len(result.tasks),
        "accepted": len(accepted),
        "ambiguous": len(result.with_status("ambiguous")),
        "unsolved": len(result.with_status("unsolved")),
        "rejected_by_the_checks": len(result.with_status("rejected by the checks")),
        # Tasks the author gave no usable answer for: nothing was checked, so no check rejected them.
        "not_written": len(result.with_status("not written")),
        "rejected_at": dict(reasons.most_common()),
        "accepted_by_shape": dict(Counter(t.proposal.outline.shape.value for t in accepted).most_common()),
        "accepted_by_difficulty": dict(Counter(t.proposal.outline.facets.difficulty for t in accepted).most_common()),
        "tables_used_by_accepted": tables,
        "tables_that_could_start_an_outline": result.proposed.drawn.tables_available,
        "seconds": round(result.seconds, 1),
        "queries_to_source": result.queries,
        "stopped": result.stopped,
        "tasks": tasks,
    }


def report_markdown(data: dict[str, Any]) -> str:
    """The report for people."""
    source = data["source"]
    lines = [
        f"# Run {data['run']}",
        "",
        f"{source['database_type']} database `{source['database']}`, snapshot `{source.get('snapshot')}`.",
        f"Seed {data['seed']}.",
        "",
        f"Designer {data['designer']['provider']} `{data['designer']['model']}`; author {data['author']['provider']} "
        f"`{data['author']['model']}`; solver {data['solver']['provider']} `{data['solver']['model']}`, shown "
        f"{data['solver']['shown']}.",
        "",
        "| | |",
        "|---|---|",
        f"| Wanted | {data['wanted']} |",
        f"| Outlines drawn | {data['outlines_drawn']} ({data['duplicates_dropped']} duplicates dropped) |",
        f"| Dropped when tried against the database | {data.get('dropped_when_tried', 0)} |",
        f"| Refused by the designer | {data['refused_by_designer']} |",
        f"| Attempted | {data['attempted']} |",
        f"| **Accepted** | **{data['accepted']}** |",
        f"| Ambiguous | {data['ambiguous']} |",
        f"| Unsolved | {data['unsolved']} |",
        f"| Rejected by the checks | {data['rejected_by_the_checks']} |",
        f"| Not written | {data.get('not_written', 0)} |",
        f"| Time | {data['seconds']:.0f} s |",
        f"| Queries to the source | {data['queries_to_source']} |",
        "",
        data["note"],
        "",
    ]
    if data["stopped"]:
        lines += [f"**The run stopped early:** {data['stopped']}", ""]
    if data["accepted"]:
        shapes = ", ".join(f"{n} {k}" for k, n in data["accepted_by_shape"].items())
        levels = ", ".join(f"{n} {k}" for k, n in data["accepted_by_difficulty"].items())
        lines += [
            f"Accepted by shape: {shapes}. By difficulty: {levels}. "
            f"Tables used: {len(data['tables_used_by_accepted'])} "
            f"of {data['tables_that_could_start_an_outline']} that could start an outline.",
            "",
        ]
    if data["rejected_at"]:
        lines += ["Rejected by the checks, by the check that failed:", ""]
        lines += [f"- {n} at `{name}`" for name, n in data["rejected_at"].items()] + [""]
    lines += ["## Tasks", ""]
    for t in data["tasks"]:
        where = f" → `{t['package']}`" if t["package"] else ""
        lines.append(f"### {t['place']}. {t['title']} ({t['status']}){where}")
        lines.append("")
        lines.append(f"{t['shape']}, {t['difficulty']}. {t['outline']}")
        lines.append("")
        if t["question"]:
            lines += [f"> {t['question']}", ""]
        if t["status"] != "accepted" and t["reason"]:
            lines += [t["reason"], ""]
        for run in t["solver_runs"]:
            lines.append(
                f"- Solver run {run.get('run')}: {run.get('outcome')}"
                + (f" — `{run['sql']}`" if run.get("sql") else "")
            )
        if t["solver_runs"]:
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def write_run(out: Path, result: RunResult, info: RunInfo, store: GraphStore) -> dict[str, Any]:
    """Write a run to `out`: a package per accepted task, `report.json` and `report.md`. Returns the report."""
    out.mkdir(parents=True, exist_ok=True)
    packaged: dict[int, str] = {}
    number = 0
    for place, outcome in enumerate(result.tasks, 1):
        if not outcome.accepted:
            continue
        number += 1
        folder = out / "tasks" / f"{number:03d}-{task_package.slug(outcome.proposal.title)}"
        task_package.write(folder, build_package(number, outcome, RunModels.of(result), info, store))
        packaged[place] = str(folder.relative_to(out))
    data = report(result, info, packaged)
    (out / "report.json").write_text(json.dumps(data, indent=2, default=str) + "\n")
    (out / "report.md").write_text(report_markdown(data))
    return data
