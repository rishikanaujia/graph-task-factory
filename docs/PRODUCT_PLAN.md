# Product plan

**Status: draft, revised 7 December 2026. Nothing here is approved; section 10 lists what the owner still has to decide.**

Working name: **Graph Task Factory**.

## 1. What it is

Point it at a database and it produces validated question-and-SQL tasks, and proves each one by running it. The tasks are then used to measure how well AI models and text-to-SQL systems query that database.

It follows the shape of a coding task factory (a tool that turns a repository into validated coding tasks), with a database in place of a repository:

| Coding task factory | Graph Task Factory |
|---|---|
| Repository | Database connection |
| Branch or commit | A **scope** (chosen tables and views) and a **snapshot** of their state |
| Repository map | The **graph**: tables, columns, stored values, joins |
| Requirement | A question in plain words |
| Reference patch | Reference SQL |
| New tests | The expected result and the rule for comparing with it |
| Evidence | The result of every check |

The problem and the evidence for it are in [PROBLEM_STATEMENT.md](PROBLEM_STATEMENT.md).

## 2. What a task is

| Part | What it is |
|---|---|
| Question | What to find out, in plain words, as given to whoever solves the task. It names no table or column |
| Reference SQL | One read-only query that answers it |
| Expected result | The rows the reference SQL returned on the snapshot, and how an answer is compared with them |
| Scope and snapshot | Which tables and views the task may use, and a fingerprint of their state when the task was validated |
| Facets | What makes it hard, read from the graph: number of joins, how many columns hold each filtered value, whether a code needs a lookup, the query's shape |
| Evidence | The result of every check that was run |

The first version generates **query tasks** only. Tasks that change a database (write a view, a migration, a data fix) are a later phase.

## 3. Who it is for

| User | What they want |
|---|---|
| Team choosing or building a text-to-SQL system | To know which model or system works best on their own database, and whether a change made it worse |
| Data engineer or warehouse owner | To see how tables really join, correct what was inferred, and review tasks before they are used |
| Builder of AI agents | A regression set that runs whenever a prompt, a model or the schema changes |
| Supplier of evaluation data | Validated tasks with evidence, exported in the formats evaluators use |
| Workspace owner | To control who can connect what, which columns' values may be read, and what it costs |

## 4. What it does

1. **Connections.** Add a database by its address and a read-only account. Test it. Secrets are stored encrypted.
2. **Scope.** Choose the tables and views tasks may be drawn from. The product records a snapshot of their state.
3. **Graph.** A background job reads the schema, profiles columns, indexes the values of lookup-like columns and infers joins. People can browse it, confirm or reject an inferred join, exclude a column, and attach notes.
4. **Runs.** Start a run: how many tasks, which shapes and difficulties. The run proposes tasks from the graph, has a model write each one, validates it, and keeps only those that pass. Its page shows each stage, each task and its result.
5. **Tasks and review.** Every accepted task has a page with its question, SQL, result, facets and checks. Tasks wait for a person to approve or reject them. A task can be edited; the edit goes through the same checks and becomes a new revision only if it passes.
6. **Task sets.** Approved tasks are gathered into a set and frozen as a version that never changes.
7. **Evaluations.** Give a frozen version to one or more solvers (a model with the schema, a model with the graph's grounding, or an outside system through the API) and see which tasks each solved, decided by comparing results. Two evaluations of the same version can be compared.
8. **Exports.** Download tasks as packages, or as records in the shape common text-to-SQL benchmarks use.

## 5. Principles

- **Models propose; execution decides.** Whether a task is accepted is decided only by running queries and comparing what they return. No model's opinion of a task, including a reviewing model's, accepts or rejects it.
- **The hard checks cannot be turned off** by any setting or flag.
- **Fail closed.** If something cannot be checked, it is treated as failed.
- **Read-only, always.** The product never writes to a connected database.
- **What is validated is what is packaged.** The expected result is what the stored SQL returned, not what a model said it would.
- **Review is a person's decision on a task the checks accepted, and nothing more.** It never changes whether a task is valid.
- **Say what a check proves and what it does not.** Agreement between solvers is evidence that a question is answerable and unambiguous; it is not proof. The product never calls a task "correct" on agreement alone.
- **Customer values are customer data.** The graph, the tasks and their results hold values copied from the connected database, and are protected like it.
- **Unknown stays unknown.** A count that was sampled says so; a figure that was not measured is not shown.

## 6. Scope of the product

**In the first version**

- MySQL and PostgreSQL connections.
- Query tasks: filters, joins, aggregates, rankings and their combinations.
- The graph, runs, tasks, review, task sets, evaluations and exports described above.
- Workspaces with roles (owner, editor, viewer), sign-in, an audit log.
- Models reached through a LiteLLM proxy or a local Ollama model, chosen per role by the workspace.
- Installation with Docker Compose on one machine.

**Next**

- Snowflake and Databricks connections.
- Portable snapshots, so a task can be run away from the source database.
- Schedules: generate, evaluate or re-check when the schema changes.
- API tokens and an MCP server.

**Later**

- Tasks that change a database: views, migrations, data fixes.

**Not planned**

- Writing to connected databases.
- Dashboards and charts.
- Hosting as a multi-tenant service run by us. The first product is installed by the customer.

## 7. Architecture in one paragraph

An **engine** (a Python library and command-line tool) holds everything about connectors, the graph, task generation, validation and solving, and knows nothing about users or HTTP. A **platform** around it (API, database of users and settings, background workers, web application) gives it sign-in, workspaces, jobs and screens. Each connection's graph is one Relate store on disk, built by a worker and read by the others. The detail is in [TDD.md](TDD.md); the engine's design is in [DESIGN.md](DESIGN.md).

## 8. Phases

| Phase | What exists at the end |
|---|---|
| 0. Engine | A command-line tool that connects to a database, builds the graph, generates and validates tasks, writes each as a package with its evidence, and scores solvers on them |
| 1. Platform | The web application: sign-in, connections, scopes, the graph, runs, tasks, review |
| 2. Product | Task sets, evaluations, exports, editing; then deployment, backups, limits, cost, the security review |
| 3. Reach | Snowflake and Databricks, portable snapshots, schedules, API tokens, MCP |
| 4. Change tasks | Tasks that write views and migrations, validated in a copy of the database |

Each phase is built in vertical slices that end with something usable. The slices are in [ROADMAP.md](ROADMAP.md).

## 9. How success is measured

- **Yield:** of the tasks a run attempts, the share accepted, and why the others were rejected.
- **Review agreement:** of accepted tasks, the share a person approves unchanged. This is the measure of whether acceptance means what it claims.
- **Separation:** whether a frozen set tells solvers apart, and whether a stronger solver has headroom left.
- **Spread:** how the accepted tasks are distributed over the schema and over the difficulty facets.
- **Cost:** model spend, source-database queries and time per accepted task.

No targets are set yet: the first measurements will say what is realistic.

## 10. Decisions

**Proposed, awaiting the owner's agreement**

| # | Decision | Reason |
|---|---|---|
| D1 | The graph store is Relate, one store per connection | It is what the project was conceived on; it runs inside the process with no server to operate; a store per connection keeps one customer database's values apart from another's |
| D2 | Users, workspaces, connections, runs, tasks and the audit log live in PostgreSQL, not in the graph | They need transactions across many writers, migrations and backups that are routine for PostgreSQL. Relate allows one writing process per store |
| D3 | Engine first, then platform; the engine never imports the platform | It lets the engine be tested without a platform database or a browser, used from the command line, and published on its own |
| D4 | Backend in Python (FastAPI, Celery); frontend in Next.js | A familiar, well-supported stack |
| D5 | Solver agreement is a hard gate, decided by comparing results | It is the only automatic evidence that a question means its SQL (see the design, section 5) |
| D6 | Query tasks only until phase 4 | A task that changes a database needs a disposable copy of it, which is a product in itself |
| D7 | No code is copied from earlier projects | Keeps the hackathon open as an option and the licence clean |
| D8 | The web application follows a design template of 39 screens made before building started, which reuses the look of an earlier design by the owner | Decided by the owner on 7 December 2026. The frontend is still written fresh to it. If a version is submitted to the hackathon, the reuse of that earlier design is disclosed |
| D10 | The application's look follows the owner's earlier design more closely than the template of D8: sections named across the top in place of the rail of icons, a centred column, cards on a grey background, figures as tiles. Still plain CSS, and no code of that design | Decided by the owner on 11 December 2026, after a review of the interface. Replaces D8's frame; see [product/R10.md](product/R10.md) |
| D9 | Models are reached two ways: a LiteLLM proxy (the default) and a local Ollama model (`qwen3:8b`). Each agent role names its provider and model, and there is no silent fallback from one to the other | Decided by the owner on 7 December 2026, following their earlier project. No fallback, unlike that project, because a task and an evaluation record which model did the work |

**Open**

1. Whether a version is submitted to the hackathon, and so whether the repository is public (see the problem statement).
2. The licence.
3. The product name, and whether the repository is renamed.
4. Whether single sign-on, notifications and schedules, which the design template shows, are added to the requirements.
