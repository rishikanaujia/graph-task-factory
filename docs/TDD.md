# Technical design

**Status: draft, revised 7 December 2026. Not built.** The engine's internals are in [DESIGN.md](DESIGN.md); this page is the system around it.

## 1. Overview

```
 browser ──► frontend (Next.js) ──► API (FastAPI) ──► PostgreSQL   users, workspaces, connections,
                                        │                          scopes, runs, tasks, reviews,
                                        │ job by name              task sets, evaluations, audit
                                        ▼
                                     Redis ──► workers (Celery) ──► engine ──► the customer's database
                                                                      │           (read-only)
                                                                      ├──► graph stores on disk (Relate),
                                                                      │    one per connection
                                                                      └──► task packages on disk
```

- The **engine** is a library. It connects to a source database, builds a graph, generates and validates tasks, and scores solvers.
- **Workers** call the engine for anything slow or that touches a customer's database or a model.
- The **API** stores records and sends jobs. It never connects to a customer's database, never calls a model and never holds a decrypted secret.
- The **reader** opens graph stores read-only and answers the API's questions about a graph over the installation's own network. It has the stores and nothing else: no database address, no queue, no key. The API never opens a store (see [platform/P4.md](platform/P4.md)).
- The **frontend** talks only to its own origin and forwards `/api` to the API. The forwarding is a route of the application that reads the API's address when a request arrives, and the application is run by its own small server, which is the one place the address of a connection is known (see [platform/P1.md](platform/P1.md)).

## 2. Technology

| Part | Choice | Note |
|---|---|---|
| Language | Python 3.12 or later | |
| Graph store | Relate (embedded), Python package `relate-db` | See [reference/relate-notes.md](reference/relate-notes.md) |
| Source databases | SQLAlchemy Core with one driver per database | For connections and reflection only, behind the connector interface |
| SQL parsing | sqlglot | For the checks: finding clauses to remove, tables and columns used, joins |
| API | FastAPI, Pydantic | |
| Platform database | PostgreSQL, SQLAlchemy 2, Alembic | |
| Jobs | Celery with Redis | |
| Models | A LiteLLM proxy (OpenAI-compatible) and a local Ollama model, behind one `LLMClient` interface | Section 5 |
| Frontend | Next.js, TypeScript | The picture of the graph is laid out with `d3-force` and drawn as SVG here ([product/R9.md](product/R9.md)) |
| Packaging | uv, Docker Compose | |

Versions are pinned when each dependency is added, with the reason for the pin beside it.

## 3. Code structure

```
graph_task_factory/
├── engine/
│   ├── connectors/    one module per database type, behind one interface
│   ├── graph/         the Relate store: schema, writes, the queries
│   ├── stages/        outline, propose, then author, validate, package (the graph build is in graph/)
│   ├── checks/        one module per check, each returning a CheckResult; HARD_CHECKS is their fixed order
│   ├── sql.py         reading SQL a model wrote: is it one read, its tables, columns, filters, joins, totals
│   ├── solvers/       the three kinds of solver, grounding, and the one place a solver's SQL is checked and run
│   ├── advisory.py    checks that are reported and decide nothing
│   ├── revalidate.py  checking an existing package again
│   ├── llm/           the model interface, a LiteLLM client, an Ollama client, a scripted fake
│   ├── compare.py     the one rule for comparing two results
│   ├── evaluate.py    scoring a solver on tasks
│   ├── pipeline.py    the run: stages in order, with the repair loop
│   └── cli.py
├── server/        API: routers, identity, settings, admin command
├── dal/           database models, session factory, test fixtures
├── workers/       background jobs that call the engine
└── utils/         shared helpers: crypto, address validation, task packages, limits
frontend/          the web application
alembic/  deploy/  docs/  .github/workflows/
```

Import rules, enforced by a test:

- `engine` imports only `utils`.
- `dal` imports only `utils`.
- `server` imports `dal` and `utils`. It never imports `engine` or `workers`.
- `workers` imports `engine`, `dal` and `utils`.
- `utils` imports nothing else from `graph_task_factory`.

Stages depend on the `LLMClient` and connector interfaces, never on a concrete client or database. Tests live beside the code they test.

## 4. The command line

| Command | What it does | Needs a model |
|---|---|---|
| `schema` | Show what a connector reads from a database: tables, views, columns, declared keys, row counts | No |
| `test` | Check a connection: whether the database answers, how many tables and views the account can read, whether the connection is encrypted, and whether the account could write | No |
| `graph` | Build the graph for a database and scope, and report what is in it | No |
| `models` | Send one small request to the model each role is set to use, and say whether it answered and where its prompts go | Yes |
| `propose` | Draw task outlines from a graph store and have the designer say what a person would ask of each | Yes; no with `--no-designer` |
| `find` | Show every column of a graph store that holds a value | No |
| `joins` | List a graph store's joins, declared and inferred, with the evidence for each | No |
| `run` | Generate and validate tasks; write `runs/<run>/tasks/<task>/` for each accepted task, and `report.md` and `report.json` for the run | Yes |
| `validate` | Check a package again against the database as it is now: is it sound, has its data changed, do the checks pass, does the SQL still return the expected result | Yes for solver agreement; no with `--without-solver` |
| `ground` | Show what a question refers to in a graph store: stored values with their columns, tables suggested with reasons, joins | No |
| `evaluate` | Score the built-in solvers on a package, a folder of packages or a run: which return each task's expected result, given only the question | Yes |
| `export` | Write a package, a folder of packages or a run as benchmark-style records in one zip archive: `records`, `bird` or `spider` field names; reference SQL and expected results each left out on request; the tables described when a graph store is given | No |

A database password is read from the environment or a prompt, never from an argument. A connection to a database server is encrypted unless `--plain` is given, and a server that offers no encryption is then refused.

## 5. Models

Two ways to reach a model, both behind the one `LLMClient` interface:

| Provider | What it is | Used for |
|---|---|---|
| **LiteLLM proxy** | An OpenAI-compatible gateway in front of hosted models. Enabled by `LITELLM_BASE_URL`; the key is `LITELLM_API_KEY` | The default for every role |
| **Ollama** | A model running on the same machine or network, `qwen3:8b` by default. No key | Work that must not leave the machine, development without a key, and roles a small model can do |

**Each agent role names its provider and model.** The roles are designer, author, solver and describer (design, section 7). A role's setting is `<ROLE>_PROVIDER` (`litellm` or `ollama`) and `<ROLE>_MODEL`; a role left unset uses `DEFAULT_PROVIDER` and that provider's default model. In the application the same choice is made per workspace in Settings, and a run may override it.

**No silent fallback.** If the model a role names cannot be reached, the work that needed it fails with that reason. It is never quietly done by the other provider: a task records which model wrote it and which models solved it, an evaluation compares named solvers, and a weaker model standing in unannounced would make both untrue. A silent fallback is a common design elsewhere; it is refused here on purpose.

**Structured output.** A model's answer is requested as structured output matching a Pydantic schema and validated every time. Each client tries up to three ways in order, because gateways and local models differ in what they honour: for the proxy, a JSON-schema response format, then a forced function call, then an instruction to answer in JSON; for Ollama, its `format` set to the schema, then to `json`, then the instruction alone. A way that is rejected, or whose answer does not fit, moves on to the next, and the way that worked goes first next time. An answer that fits no way is an error; it is never mended by guessing. A refused key, no credit, a rate limit, a server error or a timeout fails the call at once: those are not a reason to ask another way.

**What is known about the local model.** `qwen3:8b` is small. Earlier experience found, on this model and on other small ones: answers that stop part-way through a structured reply; a default context window too small for a long prompt, which is cut without an error; and "thinking" output that slows replies and breaks structured answers. So the Ollama client sets the context window and an output limit on every request and turns thinking off, each a setting. Whether `qwen3:8b` can serve as author is not assumed: slice E5 measures it, role by role, and the roles it fails at stay on the proxy.

**Privacy.** With every role on Ollama, nothing leaves the machine. The run page and the settings say, per role, where its prompts go.

**Never** hard-code a model name, a gateway address or a key. The gateway's address is a setting like the key, and is not written into any tracked file.

## 6. Storage

### 6.1 Platform database (PostgreSQL)

| Table | Holds |
|---|---|
| `users`, `sessions` | People and their sign-ins. Only a hash of a session token is stored |
| `workspaces`, `memberships`, `invitations` | Tenancy and roles |
| `connections` | Type, address, account name, the encrypted secret |
| `connection_tests`, `connection_catalogues` | Each test of a connection and how it ended; the tables and views its latest successful test could read, by name with counts |
| `scopes` | The tables and views chosen for a connection, one scope for each. Excluded columns arrive with slice P4 |
| `workspace_settings` | The personal-data settings (built in slice P4) |
| `graph_builds` | One row per build: status, stage and progress, when last heard from, the scope as built, the engine's report, or why it failed. A connection's graph is its latest build that succeeded |
| `store_removals` | Deleted connections whose graph files are still to be removed from disk |
| `runs` | One row per run: status and stage, what was asked for and the seed, the build whose graph it reads, each role's model, what proposing found, when last heard from, or why it stopped |
| `run_tasks` | One row per proposal of a run: the proposal as data, and how its task ended, with every attempt's SQL and each check's sentence. No result rows: those are in the package |
| `model_roles` | The provider and model each role uses, as the runner reported when it started. Names only |
| `tasks` | One row per accepted task: its connection, the run's row it came from, title, shape, difficulty, the tables it reads, and which revision is current |
| `task_revisions` | A task's revisions, numbered from 1: where the package is, the hash of its expected result, the snapshot it was validated on |
| `task_reviews` | Each review of a revision: approved or rejected, the reason and note, who and when. The latest is the standing; all are kept |
| `invitations` | An owner's invitation of an email address to a workspace: the role, the token's hash, when it ends, and when it was used or withdrawn |
| `model_offers` | What each provider offers, as the runner last listed it: model names, or why they are not known |
| `workspace_run_settings` | A workspace's choices about runs: each role's provider and model where it chose one, whether everything must stay on the installation, and what the start form begins with |
| `join_decisions`, `column_decisions`, `description_decisions`, `graph_notes` | What people decided about a graph: joins confirmed, rejected and added; columns excluded, included and marked; a code column's description rejected; notes; with who and when. A build keeps the snapshot of them it applied |
| `runs` | Settings, status, stage, proposals, counts, model names and token counts |
| `tasks`, `task_revisions` | A task and each revision of its package; revisions are never changed |
| `reviews` | A person's decision on a named revision |
| `task_sets`, `task_set_items` | Working lists of approved tasks of one connection, in the order they were added (slice R1) |
| `task_set_versions`, `task_set_version_items` | Frozen versions: the tasks a set held, each as a revision with hashes of its package. Written once; a trigger refuses to update them |
| `evaluations`, `evaluation_tasks`, `evaluation_attempts` | A frozen version given to solvers; whether each task could be judged; each solver's attempt at each task, written once |
| `task_edits`, `task_current` | A person's edits of a task, each checked once and kept with the check that refused it; which revision became the task as it stands, when, by whom and why. A revision (`task_revisions`) holds its own title, shape, difficulty and tables, the edit it came from and how many edits were refused before it |
| `data_checks`, `task_data_checks` | Checks of whether a connection's tasks still return their results, each asked for by a person or following a build; what each found of each revision (answers, stale, not checked), with its reason and the tables that had changed. Every check is kept; a revision's standing is its latest that learned something |
| `model_settings` | A workspace's model endpoints, with encrypted keys |
| `usage_lines`, `model_prices`, `workspace_cost_settings` | What model work used and cost, by provider and model, costed at the price in force; the prices; a workspace's monthly limit. A line and a price are never changed |
| `api_tokens` | Hashes of tokens |
| `audit_log` | Who did what; never changed or removed |

Curation is stored in PostgreSQL as the record of what people decided and written into each new graph by the build, so a graph can always be rebuilt from the source database plus PostgreSQL.

### 6.2 Graph stores (Relate)

- One store per connection, under a data directory, at a path made from ids, never from a name a user typed: `stores/<connection id>/<build id>`.
- A build writes to a new store beside the current one. When it finishes, one write marks it succeeded, and a connection's graph is its latest build that succeeded. The store before it is kept until the build after, so that readers have let go; anything older is removed then.
- Only a worker running a build writes a store. Everything else opens stores read-only; for the application's pages that is the reader, which keeps the few most recently used stores open and touches them from one thread, because a Relate connection may be used only by the thread that opened it. This follows from Relate allowing one writing process per store. Recording which accepted tasks use which parts of the graph (`USES`) is therefore done by the build, from the stored tasks, not by a run.
- The whole of a store is held in memory while open. The number of stores open at once, and a size limit per store, are settings with measured values.

### 6.3 Task packages

A task's package ([reference/task-package.md](reference/task-package.md)) is stored on disk and read only through one module that checks it first, so that a page and a download see the same thing or neither does.

### 6.4 All three hold customer data

Graph stores, task packages and evaluation results contain values and rows copied from a customer's database. Their directories have restricted permissions, sit on an encrypted volume in production, are in backups, and are removed when the connection is deleted. Result rows are stored only inside packages and evaluation results, never in logs.

## 7. API

Every route under a workspace checks membership; a workspace the caller does not belong to answers as not found. Routes in outline:

| Area | Routes |
|---|---|
| Identity | sign in, sign out, the caller's account |
| Workspaces | list, members, invitations |
| Connections | list, create, read, change, delete, test |
| Scopes | read the tables and views on offer, choose; exclude columns (slice P4) |
| Graph | start a build, its status; tables, columns, values, joins; search values (all read through the reader); confirm, reject or add a join; notes |
| Runs | start, list, read (stages, proposals, tasks), cancel |
| Tasks | list, read, download, edit (as a new revision once validated), history |
| Review | queue, approve or reject a named revision |
| Task sets | create, add and remove, freeze, read a version, download |
| Evaluations | start, read, compare two of the same version |
| Settings | models, generation defaults, limits, export rules, API tokens, usage, audit log |

Rules: one error format; an unexpected failure returns a fixed message; no response schema has a field for a secret; a response built from stored data is built field by field; the API never accepts a status or a check's result from a request. The OpenAPI document is generated and the frontend's types are generated from it.

## 8. Background jobs

| Job | What it does |
|---|---|
| Test a connection | Connects, checks the account can read the scope, and reports whether it can also write |
| Build a graph | Environment and graph stages, storing progress as each finishes; marks its record as alive while it works, and stops when cancelling is asked for. Runs on a queue and in a service of its own |
| Remove stores | Removes the graph files of deleted connections; also done by a builder when it starts and before each build |
| Run | Propose, author, validate, package; stores the proposals when they are selected and each task when it is decided |
| Evaluate | Checks every package against the version's record, runs each reference again, gives each judged task to each solver; stores each result as it is decided |
| Check an edit | Reads the outline from the package the edit starts from, runs the nine hard checks on the person's title, question and SQL, and writes a passed edit's package before its revision |
| Check data | Runs each task's reference SQL again and compares the result with the recorded one; writes each task's standing as it is decided. On the builder's queue; asked for by a person, and by the builder itself after each build that succeeds |

A job claims its record with one conditional update, so two workers cannot run the same one, and every later write is conditional on the work still being that worker's. A second start of a run finds what the first stored and carries on; it never asks a model again for what it already has. A job must not depend on its own clean-up having run.

## 9. Security

- **Read-only.** The engine sends only reads. A query written by a model, the author or a solver, passes an allow-list (one statement, `SELECT` or `WITH`, no writing keyword, only functions that compute a value, only the scope's tables by their own names, no column that is off limits by name, by a star or as a whole row) and runs in a read-only transaction where the database has one, with a row limit and a time limit. Connection testing warns when the account can write, because the allow-list cannot see side effects inside functions. Whether it can is read from the database's record of the account's rights; no write is attempted to find out.
- **Encrypted connections.** A connection to a source database is encrypted or plain as its settings say, never whichever the driver would have chosen, and one that should be encrypted and is not is refused. The server's certificate is not checked yet: this stops someone listening and does not prove which server answered.
- **Secrets.** A connection's password and a model's key are sealed with a public key from the environment, and opened only in a worker, which alone has the private key: the API can add a secret and can never read one back. A sealed secret is bound to its record and does not open on another. Without the key, saving is refused. Secrets are never logged or returned.
- **Addresses from users are untrusted.** A database address or a model endpoint is validated when saved and again when used: allowed schemes and ports, and no address that resolves to a private network or to the product's own machine unless a setting names it. Link-local addresses, a cloud provider's metadata service among them, are refused whatever the setting says. A worker connects to the address it checked, not to the name again.
- **Personal data.** A build marks columns that look like personal data, by name and by the shape of sampled values, with fixed rules (design, section 3). Marked columns' values are never indexed, never sent to a model and never in a task. This lowers exposure; it is not a guarantee, and the settings screen says so.
- **Customer values go to a model.** Generating a task sends column names and stored values of the scope to the configured model, and solving sends the schema. The product says so before a run starts; a column can be excluded; columns whose names suggest personal data are excluded by default; and the model endpoint is the workspace's own choice.
- **Model output is data.** SQL from a model is parsed and checked, never run on trust. Text from a model is shown as text, never interpreted as HTML, and a download is sent to be saved.
- **A solver never sees the answer.** The reference SQL and expected result are not in anything a solver is given, and an export can leave them out.
- **Sign-in.** Sessions are database records; passwords are hashed with Argon2id; failed attempts are counted and the guard fails closed.
- **Audit.** Every change in a workspace is recorded in the transaction that makes it.
- **Limits.** Row and time limits on every source query, kept by this side too when a server does not; caps on a build's source queries, and a run's bounded by its counts; a spending limit on model work that fails closed; a bound on a request's size, on how many passwords are checked at once, on connections in a workspace, on what a result and a model's reply may hold. See [SECURITY_REVIEW.md](SECURITY_REVIEW.md), area 11.

## 10. Deployment

Docker Compose on one machine for the first version: frontend, API, worker, builder, reader, PostgreSQL, Redis, and volumes for graph stores and task packages. With `GTF_ENVIRONMENT=production`, the API, the workers and the reader refuse to start on an unsafe configuration and say every reason (an address that is not https; a missing, short or well-known password or token; a missing or mismatched sealing key; a data folder that is missing or open to every account; tables not at this version's migration); see [product/R7.md](product/R7.md). The services connect to the platform database as an account of their own, which owns nothing and is no superuser; only the migrations and a restore use the tables' owner. Backups cover PostgreSQL and the volume of graphs and tasks (`deploy/backup.sh`, `deploy/restore.sh`), and never `deploy/.env`. The deployment guide is [DEPLOYMENT.md](DEPLOYMENT.md).

## 11. Testing

- The engine's tests need no model, no network and no external database: a scripted model that returns pre-set answers in order, and source databases as SQLite files built in a temporary folder.
- Every hard check has two tests: a valid task passes it, and a task broken in exactly that way fails it.
- End-to-end tests run the whole pipeline on a small fixture database with the scripted model.
- Tests against real MySQL and PostgreSQL containers, and the one that calls a real model, are opt-in through environment variables (`GTF_MYSQL_TESTS`, `GTF_POSTGRES_TESTS`). The MySQL tests only read a database that is already there. The PostgreSQL tests make a schema of their own with the driver, fill it and drop it, so they can run on any empty server; the connector under test is only asked to read.
- Platform tests run against a real PostgreSQL and Redis started for the tests, each in a transaction that is rolled back. As built in slice P1: the database is the one `GTF_TEST_DATABASE_URL` names; the tests make a schema in it, run the migrations there and drop it, and are skipped without the variable. Since slice P2 one test sends a job through a real Redis to a real Celery worker; it needs `GTF_TEST_REDIS_URL` and is skipped without. Everywhere else the queue is replaced by a recorder and the job is called directly.
- Every API route has tests for the normal case, no session, and a workspace the caller does not belong to.
- A test compares the database models with the migrations; another enforces the import rules.
- CI runs lint, format check and tests on every pull request, and builds the images.

## 12. Open questions

1. How many graph stores can be open at once, and how large one can be. To be measured in the first Relate slice.
2. Answered on 8 December 2026: a store can be read by one process while another writes a different store in the same data directory. The reader served a connection's graph while the builder built its next one.
3. How a snapshot's checksum is computed per database type at acceptable cost.
4. Answered on 11 December 2026: the graph is laid out with `d3-force` alone, and drawn as SVG in the frontend (slice R9).
5. How an outside system is evaluated: it calls our API for questions and posts answers, or we call its endpoint.
