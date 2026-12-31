# Roadmap

**Status: draft, revised 8 December 2026. Engine slices E1 to E11, the whole of phase 0, are built, and platform slices P1 to P4. Solver agreement now decides acceptance, but it has only been run with one small model playing every part, and no accepted task has been read by a person yet. E5's gateway client has not been run against a real gateway yet.**

Work is done in vertical slices. Each slice ends with something that runs and is measured before the next starts. Requirement identifiers refer to [SRS.md](SRS.md).

## Phase 0: the engine

| Slice | What works when it is done | Needs a model | Status |
|---|---|---|---|
| E1 | Project skeleton: packaging, lint, tests, CI, the import-rules test, data models, the connector and model interfaces, a scripted model, and a MySQL connector that lists the development database's tables and columns | No | Built; run on the development database (below) |
| E2 | A Relate store is written and read back: tables and columns as a graph. Measures how large a store is in memory and how long it takes to build and open | No | Built; measured on the development database and at scale (below) |
| E3 | Scope and snapshot; column profiles and roles; values of lookup-like columns indexed with caps; a report of what was skipped | No | Built; run on the development database (below) |
| E4 | Joins inferred from names and value overlap, with evidence and confidence. `graph` and `joins` commands | No | Built; run on the development database (below). Linking code columns to their descriptions is left for later |
| E5 | The LiteLLM and Ollama clients with structured output, the role-to-model mapping, `models` command. Measures which roles the local `qwen3:8b` can do | Yes | Built; the local model measured (below). The gateway client is tested against a pretend gateway only: no gateway address or key was available |
| E6 | Outlines drawn from the graph, facets, the designer, duplicate detection. `propose` command | Yes | Built; run on the development database with the local model (below). Shapes drawn: filter, join, aggregate, ranking |
| E7 | Tasks end to end: the author, checks 1 to 7, the repair loop, the result comparison rule, `run` command | Yes | Built, with a ninth check added (the SQL follows its outline); run on the development database with the local model (below) |
| E8 | Solvers (schema only, schema with values) and check 8, solver agreement. Advisory checks | Yes | Built; run on the development database with the local model (below). The advisory check of question coverage is not built |
| E9 | Task package, evidence file and run report; `validate` command; packages reproduced by hand from their own contents | Yes | Built; packages written from a run on the development database, re-validated, and one reproduced by hand (below) |
| E10 | Grounding and the grounded solver; `evaluate` command. Solvers compared on generated tasks and on the five hand-written questions | Yes | Built. The comparison was run and decides nothing: the local model solved no task with any solver (below) |
| E11 | A PostgreSQL connector, proving the interface. The pipeline run on a second database | Yes | Built. The pipeline ran on a PostgreSQL database with 12 lines changed outside the connector (below) |

Slice E2 comes early on purpose: the design rests on what Relate does in practice (store size in memory, full-text search behaviour, read-only opening), and the documentation has only been read, not tried. See [reference/relate-notes.md](reference/relate-notes.md).

After E9, a person reads a sample of accepted tasks. The share they would approve is the first real test of whether acceptance means what it claims; the design's open question 1 is answered there, before the platform is built on it.

## Phase 1: the platform

| Slice | What works when it is done | Status |
|---|---|---|
| P1 | Sign-in, workspaces, roles, the application shell | Design agreed, [platform/P1.md](platform/P1.md). Built, in three parts: records, sign-in, sessions, roles, the API and the admin command; the application frame; and a Compose file that runs them, with [RUNNING.md](RUNNING.md) |
| P2 | Connections: add, test, list, delete, with encrypted secrets | Design agreed, [platform/P2.md](platform/P2.md). Built, in four parts: the engine's connection check and the `test` command; the records, sealed passwords, address rules and the worker's job; the API's routes, the Celery worker and Redis, in Compose and CI; and the screens |
| P3 | Scopes and graph builds: choose tables and views, build, progress, the graph store swap | Design proposed and building started at the owner's word, [platform/P3.md](platform/P3.md). Built, in four parts: the engine's build reports progress and can be stopped; the connection test keeps the list of tables, and a scope is chosen from it on its own page; builds run in a builder service of their own, replace the graph only when whole, and can be cancelled; and a connection's page shows the build under way and the finished graph's report |
| P4 | The graph: tables, columns, values, joins and their evidence; value search; confirm, reject and add joins; exclusions; notes | Design agreed, [platform/P4.md](platform/P4.md). Built, in five parts: the engine's build applies a person's decisions about joins and columns, writes notes, and can keep personal data from being a join key; a reader service opens graphs read-only and answers questions about them; the application shows a graph's tables, columns, values and joins with their evidence, and finds a value; an editor confirms, rejects and adds joins, excludes, includes and marks columns, and writes notes, each shown at once and applied at the next build; and an owner sets how the workspace has personal data recognised |
| P5 | Runs: start, stages, proposals, tasks, rejections with reasons; carrying on after an interruption | Built on 8 December 2026 in four pull requests; design and what was built in [platform/P5.md](platform/P5.md). An editor starts a run from a connection's graph and is told first what will be sent to which model; a `runner` service carries it out, stored as it goes; the run's page shows each task with every attempt and the reason for each refusal; a run can be cancelled, and one that is interrupted carries on. Accepted tasks are packages on disk; reading and reviewing them is P6 |
| P6 | Tasks and review: the task page with the part of the graph it uses, the review queue, download | Built on 8 December 2026 in four pull requests; design and what was built in [platform/P6.md](platform/P6.md). Every accepted task is a record with a page: its question, reference SQL, the result it returned, the part of the graph it uses and how that stands now, and every check. An editor approves it or rejects it with a counted reason; any member downloads a task or a connection's approved tasks as packages. Editing, revisions and checking a task again against the database are phase 2 |
| P7 | Members, invitations, the audit log, model settings, generation defaults | Built on 8 December 2026 in five pull requests; design and what was built in [platform/P7.md](platform/P7.md). An owner manages members and invites people by a link that only the address it names can accept; reads the audit log; chooses each role's model from what the installation offers and can keep everything on the installation; and sets what a run starts with. A run may name its own models. With it, phase 1 is built |

Each platform slice gets a short design, written and agreed before it is built.

## Phase 2: the product

Each slice of phase 2 gets a short design too, in `docs/product/`, agreed before it is built.

| Slice | What works when it is done | Status |
|---|---|---|
| R1 | Task sets and frozen versions | Design agreed, [product/R1.md](product/R1.md). Built: an editor gathers approved tasks of one connection into a named set; freezing makes a numbered version that the database refuses to change, recording a hash of each task's question, SQL and result; a version is read and downloaded whole, each package checked against that hash. The Task sets pages make, fill and freeze a set and show a version |
| R2 | Evaluations and comparing two | Built on 9 December 2026 in four pull requests; design and what was built in [product/R2.md](product/R2.md). An editor gives a frozen version to up to six solvers, each a way of showing the database and a model. Every package is checked against the version first; a task whose reference SQL no longer returns its result is not judged; each solver makes one attempt at each judged task, stored as it goes. Figures are tasks solved of the tasks judged. Two finished evaluations of one version are compared, and an evaluation's results are downloaded without solutions |
| R3 | Editing a task, revisions, restore | Built on 9 December 2026 in four pull requests; design and what was built in [product/R3.md](product/R3.md). An editor changes a task's title, question or reference SQL; the edit goes through the nine hard checks on the runner and becomes the task's next revision only if every one passes, its package written first. A refused edit changes nothing and is kept with the check that refused it, and a revision says how many were refused before it. SQL that leaves the task's outline gives a revision with no outline, its shape and difficulty not measured. A new revision waits for review. Revisions are listed, two are compared, and an earlier one is restored without being checked again |
| R4 | Exports in benchmark-style records, with parts left out on request | Built on 9 December 2026 in three pull requests; design and what was built in [product/R4.md](product/R4.md). A frozen version is exported as one record for each task, in this product's own field names or those of BIRD's or Spider's records, with the expected results in a file of their own and the tables described from the graph. The reference SQL and the expected results are each left out on request, and the export says so in its description, its README and its name. Every package is checked against the version's record first. An export names no person and no connection, and is audited. The command line exports a run the same way. These are record shapes, not those benchmarks: no database is shipped |
| R5 | Stale tasks: checking again and re-validation | Built on 9 December 2026 in four pull requests; design and what was built in [product/R5.md](product/R5.md). The application knows, for each task, whether its reference SQL still returned its recorded result when last checked: still answers, stale, or not checked. A check is asked for by an editor, for a connection or one task, and follows each build of the graph that succeeds; it runs on the builder and asks no model. A task is stale only when its result no longer comes back; a changed table is reported beside it. A set holding a stale task does not freeze. A stale task is re-validated as an edit that changes nothing, through the nine checks, and its new revision waits for review |
| R6 | Cost: usage per workspace, prices, a monthly limit | Built on 9 December 2026 in four pull requests; design and what was built in [product/R6.md](product/R6.md). What every run, evaluation and edit asked of models is counted as it goes and costed at prices set for the installation with the admin command; a cost is never shown as whole when part of it is not known. Every member reads the workspace's cost by month, kind of work and model; an owner sets a monthly limit. At the limit new work that asks a model is refused, and a run or an evaluation stops before its next task, keeping what it decided, to be carried on when the limit allows |
| R7 | Production configuration checks, the deployment guide, backup and restore | Built on 9 December 2026 in three pull requests; design and what was built in [product/R7.md](product/R7.md), and the guide is [DEPLOYMENT.md](DEPLOYMENT.md). With `GTF_ENVIRONMENT=production` every service refuses to start on an unsafe configuration and says every reason. `deploy/backup.sh` and `deploy/restore.sh` back up and restore the platform database and the volume of graphs and tasks, restoring only into an empty installation, and a check says whether the data is whole. The guide covers installing behind a proxy with TLS, what to keep safe, upgrading, changing secrets and removal, and lists what was not tried: Linux, a public certificate, another machine |
| R8 | A security review against the rules in the technical design, and its findings fixed | Done on 10 December 2026 in six pull requests; design in [product/R8.md](product/R8.md), findings in [SECURITY_REVIEW.md](SECURITY_REVIEW.md). All twelve areas reviewed, each with a second independent read. Ten high findings, all fixed: a person kept from signing in, seven ways for a task's SQL to read what it may not, no bound on a request's size, a sign-in flood. Every medium finding fixed or recorded as a known limit with its reason. The services connect to the platform database as an account that is no superuser; CI audits the dependencies weekly; a test walks every route. No way to write to a connected database, or to run script in a member's browser, was found |
| R9 | A picture of the graph | Built on 11 December 2026; design in [product/R9.md](product/R9.md). A member sees a connection's tables as boxes and its joins as arrows, each drawn by whether it is used for tasks, with decisions not yet built shown as such; a box opens its table. Laid out with `d3-force`, the same graph always giving the same picture. Past 120 tables, a table and its neighbours are drawn |
| R10 | The application's look, and a workspace's home in figures | Built on 11 December 2026, at the owner's request after a review of the interface; design in [product/R10.md](product/R10.md). Sections named across the top in place of the rail of icons, a centred column of cards on a grey background, and a home page that shows a workspace's connections, tasks by review, runs and evaluations as figures, from routes that already exist. No behaviour changes |
| R11 | Where buttons go, how cards and tables are laid out, and the key pages | Built 12 December 2026, as agreed with the owner that day; design in [product/R11.md](product/R11.md). Broken and squeezed tables mended; one place for a page's, a section's and a form's actions; every table on a card; a task's page in two columns with its review in view; a run's and a connection's page leading with how they stand. No behaviour changes |
| R12 | Trying the web application with one command, on a database that comes with it | Built 12 December 2026, as agreed with the owner that day, and tried from a copy of the repository; design in [product/R12.md](product/R12.md). `deploy/setup.sh` writes `deploy/.env` with fresh secrets and prints none; a Compose profile starts a made-up PostgreSQL to connect to, with an account that can only read |
| R13 | A flag is not an amount, and a join does not repeat a list | Built 12 December 2026, as agreed with the owner that day; design and what was seen in [product/R13.md](product/R13.md). A number with two values becomes a category, so a 0/1 flag is never totalled; check 7 refuses a list whose result repeats rows because of a join, and list outlines ask for each value once |
| R14 | Building a graph starts from choosing its tables, from the Graph page too | Built 12 December 2026, as agreed with the owner that day; design in [product/R14.md](product/R14.md). The Graph page builds; every build goes through the scope page, whose first action is "Save and build", with every table ticked when nothing was chosen yet. No route changes |
| R15 | Trying the application as a demo account, from the sign-in page | Built 12 December 2026, as agreed with the owner that day; design in [product/R15.md](product/R15.md). "Try the demo" signs in as an account set by `GTF_DEMO_ACCOUNT`, an editor and owner of nothing, only while every workspace it is in has a spending ceiling; `gtf-admin make-demo` makes it, its workspace and its ceiling |
| R16 | Signing up, and resetting a forgotten password, by a link sent by email | Built 12 December 2026, as agreed with the owner that day; design in [product/R16.md](product/R16.md). Off by default. The answer never says whether an account exists; the worker makes each link's token and sends it, and only the worker has the mail server's password; a sign-up's workspace has a ceiling on spending |
| R17 | Outlines nearer BEAVER's questions: several conditions, lists of values, exclusions, flags, `min` and `max`, two measures, groups kept by their count, and codes read through a lookup table (`DESCRIBES`) | Design agreed 21 December 2026: [product/R17.md](product/R17.md). Pull requests 1 (conditions and kinds of filter) and 2 (minimum, maximum, a second figure, floors on groups) open; 3 (trying outlines before a model is asked) and 4 (`DESCRIBES` in the build and the lookup facet) open; 5 (showing pairs and rejecting one in the application) open; 6 (preferring a description that does not repeat its code) open; 7 (telling the author which column the question must name) built |

**Published on 11 December 2026** for the Relate hackathon, under the Apache License 2.0: the reviewed tree, without its history, as a public repository. For someone trying it, the repository ships a sample, the made-up shop as one SQLite file (`examples/shop.sqlite`, made by `dev_tools/make_sample.py` from the rows the PostgreSQL development database is seeded with), and its graph already built (`examples/shop.store`); a test holds the two together. On that sample, with `qwen3:8b` in every role, a run of four proposals accepted one, found two ambiguous and refused one at "every clause matters", in 78 seconds.

## Phase 3: reach

| Slice | What works when it is done | Status |
|---|---|---|
| X1 | Snowflake connector | Not started |
| X2 | Databricks connector | Not started |
| X3 | Portable snapshots | Not started |
| X4 | Vector matching of values in grounding | Not started |
| X5 | Schedules, and starting work when a snapshot changes | Not started |
| X6 | API tokens; evaluating an outside system | Not started |
| X7 | The MCP server | Not started |

## Phase 4: tasks that change a database

Not planned in detail. See the requirements, section 16.

## Measurements

**Slice E1, 7 December 2026.** `graph-task-factory schema` on the development database (BEAVER's `dw`, MySQL 8.4 in a local container):

| What | Result |
|---|---|
| Tables, views | 97, 0 |
| Columns | 1,530: 1,366 text, 107 integer, 57 number |
| Tables with a primary key | 0 |
| Declared foreign keys | 0 |
| Rows, counted exactly | 421,707 (MySQL's own estimates add up to about 414,000) |
| Tables with no rows | 5 |
| Time to read the schema | under 1 second, in 3 queries |
| Time with every table counted | about 2 seconds |

The session was confirmed read-only with the time limit asked for, by reading MySQL's own session settings. The suite has 56 tests: 50 need no model, network or database server; 3 read this database and run only when switched on; 3 check the import rules of packages that do not exist yet and are skipped until they do. CI passed on the pull request for this slice.

**Slice E2, 7 December 2026.** Relate 1.5.0, Python 3.12, on one laptop (macOS, Apple silicon). One run of each; treat the figures as the order of magnitude, not as benchmarks.

`graph-task-factory graph` on the development database, which writes tables, columns and declared keys:

| What | Result |
|---|---|
| In the store | 97 tables, 1,530 columns, 0 declared joins |
| Reading the source | 0.5 to 1.0 seconds |
| Writing the store | 0.2 to 1.1 seconds |
| Opening it read-only and counting | 0.02 seconds |
| Size on disk | 68 KB |
| Read back | equal to what the connector read |

What a store costs as values are added, from `dev_tools/measure_store.py`: synthetic stores shaped like the design's graph, with 200 columns, each value held by one column (four in five) or three, so about 1.4 `HAS_VALUE` edges per value. Each store was opened in a fresh process; memory is how much that process's peak memory grew.

| Values | Build | Disk | Open and count | Memory | Per value in memory |
|---|---|---|---|---|---|
| 20,000 | 0.5 s | 0.9 MB | 0.1 s | 44 MB | about 2.2 KB |
| 100,000 | 3.6 s | 4.5 MB | 0.5 s | 142 MB | about 1.4 KB |
| 500,000 | 22 s | 22 MB | 7.0 s | 437 MB | about 0.9 KB |
| 1,000,000 | 38 s | 45 MB | 5.9 s | 649 MB | about 0.6 KB |

What this says for the design:

- **Memory, not disk, is the limit.** A million values is 45 MB on disk and about 650 MB in memory. The per-value cost falls as a store grows, so there is a fixed part of a few tens of MB per open store.
- **A store of a few hundred thousand values is comfortable**; the development database has about 420,000 rows in all, and far fewer distinct lookup values. A cap in the low hundreds of thousands of values per connection keeps one store under about half a GB.
- **Opening is not free above a few hundred thousand values** (6 to 7 seconds at 500,000 and above), so a store should be opened once and kept, not per request. The 500,000 figure being slower than the 1,000,000 one is a single run each and is not explained.
- **Finding which columns share values with a column**, the query join inference rests on, took 3 to 180 ms.
- Looking a value up by its exact text took under 0.1 ms; the texts looked up were not in the store, so this is the cost of a miss.

Relate's behaviour that the design depends on was tried and is recorded in [reference/relate-notes.md](reference/relate-notes.md): one writing process per store, readers beside the writer, read-only stores refusing writes, and full-text search on the development database's awkward spellings.

**Slice E3, 7 December 2026.** `graph-task-factory graph` on the development database, with the default limits (5,000 values per column, 300,000 per connection). One run.

| What | Result |
|---|---|
| Snapshot | `s-9864ff6`; every one of the 97 tables has an exact row count and a checksum |
| Column roles | 413 category, 316 name, 242 identifier, 209 measure, 199 empty, 145 date, 6 free text |
| Columns indexed | 701 of 1,530 |
| Values indexed | 168,776 distinct texts, held 298,331 times by columns |
| Left out by the cap per connection | 10 columns, the ones with the most values; 348,331 values were there to index |
| Cut by the cap per column | 19 columns have more than 5,000 distinct values |
| Marked as personal data | 32 by name (19 `address`, 7 `email`, 6 `phone`), 0 by values |
| Queries to the source | 1,372, in 13 seconds |
| Writing the store | 9.6 seconds; 10.6 MB on disk |
| Opening it in a fresh process | 0.85 seconds, and about 340 MB of memory |

`graph-task-factory find` on that store, against what was counted by hand in the source on the same day:

| Value | Columns holding it | Counted by hand |
|---|---|---|
| Mathematics | 57 | 54, exact case only |
| Electrical Eng & Computer Sci | 18 | 18 |
| Provost Area | 11 | 11 |
| RESIDENT | 9 | 9 |
| Harvard Cross-Enrollment Prog | 9 | 9 |
| 2012SU | 13 | 17, four of them in key columns, which are not indexed |
| Student | 3 | 3 |

What this showed:

- **The graph answers "where is this value stored" in one lookup**, and agrees with the source. It finds a value whatever its case, which is why Mathematics has three more columns than the exact-case count.
- **Memory is higher than the synthetic estimate.** About 340 MB for 298,000 column values, a little over 1 KB each. The cap of 300,000 holds a store to roughly that.
- **The cap per connection was reached on a modest database.** Giving the smallest columns first call meant only the 10 largest name columns lost out (subject titles, user names, city names); with first-come order, 51 columns did.
- **The design's rule that numbers stored as text are not categories loses real lookups.** 89 columns fall under it, 33 of them with 50 or fewer distinct values, among them the academic years. A question about "academic year 2008" cannot be drawn from the graph while the rule stands. It is kept as designed for now and raised as a decision.
- **`address` marks building addresses.** 19 of the 32 columns marked as personal data are street addresses of buildings and their keys, which are not personal. The word list is a setting; the default may be too broad.
- **A column named like a key is never indexed.** That is where 4 of the 17 homes of `2012SU` went, and why building key `32` cannot be found by value. Join inference in the next slice has to measure those columns in the source instead.
- **Dates stored as text are common here:** 145 columns, most of them a load date holding one day.

**Slice E4, 7 December 2026.** `graph-task-factory graph` on the development database, which declares no keys. One run.

| What | Result |
|---|---|
| Pairs of columns proposed and measured | 1,741 |
| Measured in the graph, at no cost to the source | 1,298 |
| Measured in the source | 443, each one statement |
| Joins kept (confidence 0.3 or more) | 1,124: 692 proposed by name, 432 by values alone |
| Strong enough to make tasks from (0.8 or more) | 529: 221 many to one, 25 one to one, 283 many to many |
| Tables with at least one such join | 77 of 97 |
| Column names set aside as noise | none: the most shared usable name is in 15 of 97 tables |
| Time inferring joins | 8.6 seconds |
| Whole build | 1,815 queries to the source; about 34 seconds |

The joins used by the five reference queries (12 column pairs), against what was inferred:

| Outcome | Pairs | Which |
|---|---|---|
| Inferred at 0.8 or more | 8 | rooms to buildings and to organisations, buildings to their history, term codes to the terms table (twice), the three organisation-key joins |
| Inferred, below 0.8 | 3 | subject identifiers between subject tables: repeated on both sides and 69% to 88% contained (0.59, 0.59, 0.75) |
| Not inferred | 1 | two person tables joined on full name: they share 4% of their names |

What this showed:

- **Joins can be inferred where none is declared.** Rooms to buildings scores 1.0 with every room's building key present; term codes score 1.0 against the terms table.
- **Reading overlaps from the graph pays.** Three quarters of the pairs cost the source nothing. Measuring one pair in the source takes about 0.03 seconds once the other column's values are joined to instead of looked up one by one; the first version of that query took 0.3 to 2 seconds.
- **More than half the trusted joins have no unique side.** They are real (two tables sharing a term code) but multiply rows. This is the largest open question for task generation.
- **The data does not support every join the reference queries use.** One joins on a column where 4% of values match. The product reports that; it does not pretend otherwise.
- **Evidence by values finds lookups names miss**, such as a room's use description against the table of uses. It cannot pair two key columns with different names, because key columns are not indexed.

**Slice E5, 7 December 2026.** Ollama 0.17.7 with `qwen3:8b` on the development laptop; thinking off, context 4,096.

`graph-task-factory models` with every role on the local model: all four roles answered, by Ollama's schema-constrained output, in about a second.

`dev_tools/probe_roles.py`: five requests per role, shaped like each role's work, on a three-table database made by the tool. Run twice.

| Role | Answers that fit the schema | Judged by running | Result | Time per answer |
|---|---|---|---|---|
| Designer | 10 of 10 | intent uses no column identifier | 10 of 10 | about 3 s |
| Author | 10 of 10 | SQL returns rows; question uses no column identifier | 10 of 10 | about 3 s |
| Solver | 10 of 10 | result equals the reference result | 9 of 10 | 2 to 3 s |
| Describer | 10 of 10 | a description was given | 10 of 10 | about 2 s |

The solver's one miss was a query naming a column on the wrong table, which the database refused.

What this does and does not show:

- **Structured output from the local model is reliable here.** All 40 answers fit their schema on the first way of asking. The earlier projects' trouble with small models stopping part-way did not appear with Ollama's schema-constrained output and thinking off.
- **It is a toy test.** Three tables whose columns and values fit in the prompt. It says the local model can produce the shapes each role needs and correct SQL for simple questions; it says nothing about a 97-table warehouse with ambiguous values, which is what slices E6 to E8 will measure. The author's check is also weak: rows came back, not that the question means the query.
- **The first request can take minutes on this laptop.** Memory was nearly exhausted while this ran (about 10.7 GB of 12.3 GB swap in use, with other projects' containers up), and loading the model took 140 to 270 seconds on four occasions, against 0.1 seconds once it was resident. That is the machine, not the model, but a request's time limit has to allow for it.
- **The gateway client is untried against a real gateway.** Its behaviour is held by tests against a pretend one: the three ways of asking in order, a rejected way moving on, a refused key or no credit failing at once, and the key never appearing in an error.

**Slice E6, 7 December 2026.** `graph-task-factory propose` on the development database's graph.

Drawing outlines, with no model:

| What | Result |
|---|---|
| Joins outlines may use | 246: inferred at 0.8 or more with a unique side. The 283 with no unique side are left out by default |
| 40 outlines drawn | 0.8 seconds; 10 of each shape; none repeated |
| Tables used by those 40 | 51 of the 92 that could start an outline |
| Difficulty read from the graph | 16 easy, 17 medium, 7 hard |
| The same seed again | the same 40 outlines |

The designer, `qwen3:8b` on the local machine, asked for 12 proposals:

| What | Result |
|---|---|
| Answers that fit the schema | 12 of 12 |
| Outlines it refused as something nobody would ask | 0 |
| Time | 43 seconds for the 12 |

Read by hand, the 12 intents show two problems, both about meaning and neither about form:

- **The small model invents what codes mean.** A living-group type stored as `F` became "full-time students"; a course option `W` became "the winter term"; `ASSIGNABLE = '0'` became "assignable organizations", which is likely the opposite. Three of twelve. It was told to keep a value as given when its meaning is not plain, and did not.
- **It refuses nothing.** Several outlines are things nobody would ask, such as a count of regular terms grouped by whether each is the current term, or a join that returns the same flag it filters on. All twelve were worded as if sensible.

What follows from that:

- **The outline is doing its job and the designer, at this size of model, is not.** Tables, joins, values and shapes are right by construction. Whether a task is worth asking is the part left to a model, and the local model does not judge it.
- **Code meanings should come from the data.** In the living-group case the description column sits beside the code in the same table. Linking a code to the column that describes it (`DESCRIBES`, deferred in E4) would let the outline carry the meaning, so no model has to guess.
- **Outlines need a sense of what is worth grouping by.** Flag columns grouped by flag columns come from the graph honestly and mean little. A rule that prefers columns naming things over yes-or-no flags would cut them before any model is asked.
- **A stronger model is the natural designer.** That needs the gateway, which has not been tried.

None of this is fixed in this slice; a mis-worded task is what the validation stages exist to catch, and they are next.

**Slice E7, 7 December 2026.** `graph-task-factory run` on the development database, with `qwen3:8b` on the local machine as both designer and author. One run of 12 tasks.

| What | Result |
|---|---|
| Proposed | 12 (none refused by the designer) |
| Accepted by checks 1 to 7 and 9 | 11, every one on the author's first draft |
| Rejected | 1, at `every_clause_matters`, after two repairs |
| Accepted, by shape | 3 filter, 3 join, 3 aggregate, 2 ranking |
| Accepted, by difficulty read from the graph | 2 easy, 6 medium, 3 hard |
| Time | 159 seconds |
| Queries to the source | 73 |

The one rejection is the check working: the author added a condition of its own ("offered this year") that changed nothing in the result, was told so twice, and kept it.

Two earlier trial runs found defects in the checks themselves, which were fixed: a result name used in `ORDER BY` was taken for an unknown column, and a table that only links two others was taken for unused. A stored value ending in a line break made a task that could never match; outlines now skip values with a space or line break at either end.

What this showed:

- **The pipeline works end to end.** Outline, intent, question, SQL, eight checks run against the real database, repair, and a record of every attempt.
- **Accepted does not mean correct.** Task 4 asks "which living groups are most common among full-time students"; its SQL filters a living-group type of `F`. The designer invented "full-time" in slice E6, the author carried it into the question, and every check passed, because the SQL is valid, in scope, stable and non-trivial. Task 2 has the same fault with "assignable". **Nothing built so far tests whether a question means its SQL.** That is check 8, in the next slice.
- **The checks catch what they are meant to.** Across the trial runs they refused SQL with no rows, a join the outline did not have, an unused table and an idle condition, each with a reason the author could act on.
- **A small local model writes valid SQL for these outlines.** Eleven first drafts of twelve passed. The outline gives it the tables, the joins and the stored values, which is most of what makes SQL on this warehouse hard.

**Slice E8, 7 December 2026.** `graph-task-factory run` on the development database, with `qwen3:8b` on the local machine as designer, author, solver and describer. The same 12 proposals as slice E7. One run.

| Outcome | Slice E7, without solver agreement | Slice E8, with it |
|---|---|---|
| Accepted | 11 | 2 |
| Ambiguous: solver runs agreed on another result | not checked | 8 |
| Unsolved: too few runs reached the reference result | not checked | 1 |
| Rejected by the earlier checks | 1 | 1 |

Three solver runs per task, two needed; each solver was shown ten tables (the task's own among distractors) with the stored values of their code columns. 577 seconds and 108 queries to the source for the run.

The rejected tasks were read by hand, with the solvers' SQL beside the reference SQL. In every case the question did not determine the query:

| Task | What the question left open |
|---|---|
| "…most common among full-time students" | "Full-time" was invented for a stored `F`. The check exists for this, and rejected it |
| "…root organization name and title of the unit named Lincoln Laboratory" | The SQL filters the department name; the question says "unit". Solvers filtered the unit title, in the older of two near-duplicate tables |
| "…the terms through which courses … are available" | Two columns fit "terms": a code and a description. The reference used one, the solvers the other |
| "Which material status groups had the most tips…" | The reference keeps the top five; the question never says five. Solvers also grouped by the description, not the code |
| "What is the academic term description for the Aerospace Studies department?" | Not a question anyone could answer one way; each solver guessed |
| "…buildings located in Dedham" | Solvers chose a near-duplicate buildings table and a column it does not have |

What this showed:

- **Solver agreement does what it was designed for.** It rejected both tasks whose question was invented, which every earlier check had passed, and it rejected questions that were merely loose.
- **The yield with one small model is low: 2 of 12.** The author's questions are the weak part. Its SQL was valid 11 times in 12; its questions determined that SQL twice.
- **The two accepted tasks are simple**: institutions in Hungary, and regular terms counted by whether each is current. Neither has been reviewed by a person.
- **"Ambiguous" means less than it says when one model plays every solver.** Three runs of one model on one question mostly write the same SQL, so "two runs agreed on another result" is often one opinion counted twice. The design asks for independent solvers; this run did not have them.
- **Near-duplicate tables cost tasks, as predicted.** In two of the rejections the solver chose the other of two tables that hold the same data. Nothing in a question says which is meant.
- **A looser comparison was needed for solvers.** A solver that returns the right rows with its columns in another order, an extra column, or repeated rows has answered the question. Without that rule, more tasks would have failed for reasons that are not about meaning. Values, missing rows and extra rows are still never forgiven.

**Slice E9, 7 December 2026.** `graph-task-factory run` on the development database with a new seed, `qwen3:8b` in every role, writing packages and a report.

| What | Result |
|---|---|
| Proposed | 12 |
| Accepted, and written as packages | 2 |
| Ambiguous | 3 |
| Unsolved | 4 |
| Rejected by the earlier checks | 3 (2 returned no rows, 1 had a condition that changed nothing) |
| Written | `report.md`, `report.json` and two package folders of six files each |
| Time | 420 seconds; 101 queries to the source |

Checking the packages:

- **`graph-task-factory validate --without-solver` on each:** the tables each reads are as they were at the snapshot, the eight checks that need no model pass, and the reference SQL returns the expected result again. Solver agreement is reported as not run.
- **By hand, from one package's own files:** `solution/query.sql` fed to the MySQL command-line client returns 155 rows, the same rows as `expected/result.json`.

Two runs, two seeds, the same yield: 2 accepted of 12. The accepted tasks are again simple ("Which floors have access level 1?"). What limits the yield is unchanged from slice E8: the questions a small model writes, and one model playing every solver.

**Slice E10, 7 December 2026.** Grounding on the development database's graph (rebuilt at store format 4, which adds a full-text index on value text; 10.6 MB on disk), and the three solvers scored with `qwen3:8b`.

Grounding, with no model, on the five hand-written questions:

| What | Result |
|---|---|
| Time to ground a question | 0.5 to 0.7 seconds |
| Reference tables among the ten suggested | 13 of 17 |
| Reference tables among ten chosen from table and column names alone | 15 of 17 |
| Filter values of the reference SQL that the question names, found with their columns | `Harvard Cross-Enrollment Prog` (from "Program"), `Electrical Eng & Computer Sci`, `Mathematics`, `Provost Area`, `ACADEMIC`, `MIT`, `OWNED`, `RESIDENT`, `LABS`, `Student` |
| Filter values not found | Those the question does not say: `Y`, `U`, `2012SU` (the question says "summer term of 2012"), and three labels the reference SQL itself makes up |

So grounding does what the schema cannot, which is to say where a value lives and how it is spelled there, and it is no better than names at choosing tables: common words that are also stored values ("MIT", "academic") pull in tables that are not wanted.

Solvers scored. Each is given only the question and finds its own tables in the whole scope:

| Tasks | Schema only | Schema with values | Grounded |
|---|---|---|---|
| The 2 packages of slice E9's run | 0 solved | 0 solved | 0 solved |
| 4 hand-written questions (the fifth's reference returns more than 500 rows and is left out) | 0 solved | 0 solved | 0 solved |

**The comparison decides nothing.** With this model every solver fails every task, so nothing is learned about which solver is better. On the hand-written questions 8 of 12 attempts did not run at all, most for a column the model made up. That needs a stronger solver model before it is worth reading.

**What it does show is about validation.** Both packages were accepted in slice E9 because solver runs returned the reference result, and both went unsolved here though every solver was shown the reference's tables. The difference is what the solver is shown: in validation, the task's tables among distractors chosen from the outline; here, tables it has to find from the question.

- "Which floors have access level 1?" There are three tables of floors with that column. The reference reads one; every solver here read all three. The question does not say which, and validation did not notice.
- "How many times has each assignable major use type been recorded in the history table?" Every solver counted all major use types and left out "assignable".

So solver agreement as built can accept a question that is ambiguous across the whole scope. Design open question 19.

**Slice E11, 7 December 2026.** A second database: PostgreSQL 16 in a local container, holding a made-up retail database filled by `dev_tools/seed_postgres.py` (9 tables and a view, 50 columns, 75,600 rows, every key declared, with an enum, booleans, numerics, timestamps and JSON). It is the opposite of the first development database, which is large, declares no key and is full of near-duplicate tables.

Does the interface hold? Outside the new connector module, adding PostgreSQL changed 12 lines: the type's name, its SQL dialect in three places, a schema setting, and the line that picks the connector. No stage, check or graph code changed.

| What | Result |
|---|---|
| Graph build | 47 queries, 0.6 seconds; 710 values from 22 columns; the 9 declared keys as joins, 4 more inferred |
| Proposed | 12 |
| Accepted, and written as packages | 7 (3 filter, 2 aggregate, 1 ranking, 1 join) |
| Ambiguous | 3 |
| Rejected by the earlier checks | 2 |
| Time | 244 seconds; 107 queries to the source |
| `validate --without-solver` on each package | 7 of 7 valid |
| By hand | One package's `query.sql` given to `psql` returns the rows in its `expected/result.json` |

The yield is 7 of 12 here against 2 of 12 on the first database, with the same model, seed and settings. The difference is the database: declared keys, plain names, one table per thing.

The three solvers scored on the seven packages, each given only the question, one attempt each, `qwen3:8b`:

| Solver | Solved |
|---|---|
| Schema only | 4 of 7 |
| Schema with values | 6 of 7 |
| Grounded | 7 of 7 |

This is the first time the solvers differ, and in the order the design expects: the schema-only solver filtered on `'DU'`, `'card'` and `'London'`, values that are not stored, and the solvers shown the values did not. It is seven tasks and one attempt each, and the tasks were accepted because a schema-with-values solver of the same model agreed with them, which favours that solver. It is a sign worth following, not a result.

What the run also showed:

- **An accepted task that is wrong in its words.** "Which stores are currently open in Dubai?" reads region code `DUB`, which is Dublin. The model invented the meaning of a code, the solvers were shown the same code, and they agreed. This is open question 15 again, on a database where the code's description is one declared join away.
- **A column of people's names in a task.** `customers.full_name` was not marked as personal data (`email` was), and an accepted task lists customers' names. Open question 20.

## Not on the roadmap

- A hackathon submission. Whether to make one is open (see [PROBLEM_STATEMENT.md](PROBLEM_STATEMENT.md)); if it is decided, it is added here as its own slice with its own cut of scope.
