# Relate: what the design depends on

**Status: read from the Relate 1.5.0 documentation (relatedb.ai/docs, release dated 1 December 2026) on 7 December 2026. The section "Tried" lists what has since been run on Relate 1.5.0 (PyPI package `relate-db`); everything else is still from reading only.** Where the documentation and a trial disagree, the trial wins and this page is corrected.

Relate is Neo4j's open-source (Apache 2.0) embedded graph database. It runs inside the application's process; there is no server to deploy.

## Used by the design

| Fact from the documentation | What it means here |
|---|---|
| Python package `relate-db`, imported as `relate`; Python 3.9 or later | The engine's graph layer |
| `relate.connect(path)` opens or creates a store; `read_only=True` opens one for reading | Workers write; everything else reads |
| A store is a directory, a single `.rl` file, or in memory | One store per connection, on disk |
| **One writing process per persistent store.** A second writer fails with `storage locked` | Only the build job writes a store, and it writes a new one beside the old (TDD, section 6.2) |
| A directory store can be read beside its writer; a `.rl` file cannot | Directory stores, unless a trial shows otherwise |
| **The whole graph and its indexes are held in memory**; there is no paging | Value indexing has caps; the number of open stores is limited |
| A connection belongs to the thread that opened it | Each worker thread or request opens its own |
| Cypher 25 with quantified path patterns and `SHORTEST` | Drawing connected task outlines, and join-path search in grounding |
| Default traversal depth limit of 500 hops | Far above any join chain offered |
| Full-text indexes with BM25 scoring, wildcards and fuzzy terms; no stemming or stop words by default; phrases are not read | In grounding, finding truncated and abbreviated values. Phrase handling is done by the engine before the search |
| Uniqueness and key constraints; range, text and lookup indexes | Keys for tables, columns and values |
| A single commit may be at most 64 MiB | Values are written in batches |
| Parameters as `$name` with a dictionary | No value is ever put into query text |
| Write-write conflicts are reported as retryable and not retried by the engine | Not expected with one writer; handled anyway |

## Tried

Run on 7 December 2026, Relate 1.5.0, Python 3.12, macOS. The first six are held by tests in `graph_task_factory/engine/tests/test_graph_store.py`.

| Tried | Result |
|---|---|
| A second process opening a store for writing while one writer has it | Refused: `storage locked` |
| A second process opening a directory store read-only while it is being written | Works, and sees committed data |
| A write on a store opened with `read_only=True` | Refused by Relate |
| `CREATE CONSTRAINT ... REQUIRE x IS UNIQUE`, and a duplicate | The constraint is made; the duplicate is refused with an integrity error |
| `UNWIND $rows AS r CREATE ...` with a list of maps as a parameter | Works; this is how batches are written |
| `autocommit = False`, then `rollback()` after a failed write | Nothing of the transaction remains |
| `relate.connect(path)` on a path with no store | Creates one. So a reader checks the folder exists first, or it would make an empty store |
| A node key over two properties (`REQUIRE (a, b) IS KEY`) | Requires both properties on every node of that label, including ones created without them |
| Several stores, and an in-memory store, open in one process | Works |
| Memory and open time as a store grows | See the roadmap's measurements: about 650 MB and 6 seconds for a million synthetic values; about 340 MB and 0.85 seconds for the development database's real graph of 298,000 column values |
| `MERGE (v:Value {text: r.text})` under a uniqueness constraint, in batches of 1,000 | Works; 298,000 column values written in under 10 seconds |
| A connection used from a thread other than the one that opened it (8 December 2026) | Refused: "connections are thread-affine". The reader opens, asks and closes every store on one thread of its own (`workers/reader.py`) |
| A store opened read-only from a volume mounted read-only (8 December 2026) | Works: Relate needs to write nothing to read |
| One process reading a store while another builds a different store in the same data directory (8 December 2026) | Works: the earlier graph went on answering while and after the next was built |
| `COUNT { pattern }` subqueries in a `RETURN` | Work |
| Every pair of columns that share a value, with how many: `(a:Column)-[:HAS_VALUE]->(v)<-[:HAS_VALUE]-(b:Column)` grouped by `a, b`, over 298,000 edges | Works, in a few seconds; this is what makes join inference cheap |

Full-text search, on values with the development database's awkward spellings, with `CREATE FULLTEXT INDEX ... ON EACH [v.text]` and `SEARCH v IN (FULLTEXT INDEX ... FOR $q LIMIT n) SCORE AS score`:

| Question's words | Stored value found | Note |
|---|---|---|
| Harvard Cross-Enrollment Program | `Harvard Cross-Enrollment Prog` | Found first; the matching words carry it |
| summer 2012 | `Summer Term 2012` | Found first |
| Stata building | `STATA CENTER`, then `STATA CENTER GARAGE` | The right one first, the garage close behind: the two must be told apart by more than score |
| mathematics | `Mathematics`, then `Applied Mathematics` | Exact value first |
| Electrical Engineering and Computer Science | `Computer Science and Engineering` first, `Electrical Eng & Computer Sci` second | **Wrong order.** Whole words match whole words, so the abbreviated `Eng` and `Sci` score nothing. A prefix query (`eng*`) does match them |

So full-text search finds truncated values when enough whole words survive, and ranks an abbreviated value below a longer one that shares more whole words. Grounding (slice E10) cannot rely on the top hit alone: it needs prefix matching for abbreviations and its own ranking over several candidates.

Tried in slice E10, on 1.5.0:

- A full-text query of words and prefixes, `electrical elec* engineering engi*`, matches any of them and returns abbreviated values. This is what grounding sends, 40 candidates at a time, and ranks itself.
- The query has its own syntax, and text that breaks it is an error, not an empty result: `grouping parentheses are not supported`. A question is never sent as it is. Only its words, of ASCII letters and digits, go into a query, and `and`, `or` and `not` are left out.
- The index over the development database's 168,776 values adds little: the store is 10.6 MB with it, and a question is grounded (several exact lookups and one search) in 0.5 to 0.7 seconds.
- Adding the index changed the store's format number to 4; a store built before is refused and has to be rebuilt.

Tried on 11 December 2026, on 1.5.0, when the sample graph was put in the repository (`examples/shop.store`):

- A store copied to another folder opens read-only and answers, so a store can be shipped as files.
- It is a folder, and every file in it is needed. Without the write-ahead log (`wal/*.log`, 8 bytes here) it is refused, `read-only open requires an existing WAL`; without the `.relate.lock` and `.relate.writer` markers it is refused as not a database. The repository's ignore rules leave out `*.log`, so the sample's log is named back in.
- Opening it to read does not change it: every file was the same before and after a run that read it throughout.

## Used later, with known limits

| Fact | Consequence |
|---|---|
| **Vector search is an exact scan**: every search scores each indexed vector. The HNSW options are stored but not used | Vector matching (slice X4) is workable for value sets of modest size only; the ceiling has to be measured |
| The built-in hybrid `COMBINE` search is a preview feature behind `RELATE_PREVIEW=hybrid-search` | Not used. Combining text and vector results is done in plain Cypher or in Python |
| `relate serve` exposes a store over MCP, Bolt and HTTP, read-only if asked | A possible base for the MCP server (slice X7), to be weighed against writing our own tools |
| The command-line tool sends anonymous usage metrics by default; the embedded Python API does not | The product uses only the embedded API. If the command-line tool is ever shipped in an image, its telemetry is turned off |

## Not known yet

1. How memory splits between value nodes and `HAS_VALUE` edges; only their sum was measured.
2. Why opening a 500,000-value store took longer than a 1,000,000-value one in a single run each.
3. How a weighted cheapest path is best written, since `SHORTEST` counts hops.
4. Behaviour when a store written by one Relate version is opened by a later one. The documentation says the format migrates forward on first writable open and cannot go back.

## Parts of the documentation not read

The reference pages for Bolt, the HTTP API, the full flags table, output modes, the function and procedure catalogues, and the per-host MCP configuration. The end of the Python API reference (exceptions and limits) was read less exactly than the rest.
