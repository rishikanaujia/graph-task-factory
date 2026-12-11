# CLAUDE.md

Guidance for working in this repository.

## What this is

Graph Task Factory (working name; the repository is `auto-relate`): point it at a database and it produces validated question-and-SQL tasks (question, reference SQL, expected result, evidence), for measuring how well AI models query that database. It builds a graph of the database's tables, columns, stored values and joins in Relate (Neo4j's embedded graph database), draws tasks from that graph, and accepts only tasks that pass checks decided by running queries.

It is a coding task factory applied to a database: a connection in place of a repository, a scope and snapshot in place of a commit, the graph in place of the repository map, reference SQL in place of a patch.

It is an engine (a Python library and command-line tool) and a web platform around it, in one repository. The engine is built first.

**The docs describe the target; check `git ls-files` for what exists.** `docs/ROADMAP.md` says which slices are built. Each doc states its own status.

## The goal

A production-ready product. The Relate by Neo4j hackathon (closes 11 December 2026) is where the idea came from; since 7 December 2026 its date does not decide scope or order. Do not cut scope to meet it unless asked.

## Agree the plan before writing code

Do not start implementing from a general instruction. State what will be built and where it fits in the roadmap, and get agreement. New scope is added to the docs first, then built.

## Where things are decided

| Question | Document |
|---|---|
| What problem, and why? | `docs/PROBLEM_STATEMENT.md` |
| What is the product, for whom, in what phases? | `docs/PRODUCT_PLAN.md` |
| What must the system do? | `docs/SRS.md` (numbered requirements, for example `VAL-8`) |
| How does the engine work? | `docs/DESIGN.md` |
| How is the system built? | `docs/TDD.md` |
| What is next? | `docs/ROADMAP.md` |
| How is an installation run for other people? | `docs/DEPLOYMENT.md` |
| What has the security review found, and what limits are known? | `docs/SECURITY_REVIEW.md` |
| What does a task look like on disk? | `docs/reference/task-package.md` |
| What does Relate do and not do? | `docs/reference/relate-notes.md` |
| What is the development database? | `docs/reference/beaver-questions.md` |

When behaviour changes, update the document that describes it in the same change. If the docs disagree with each other, say so and ask.

## Design rules that must hold

- **Models propose; execution decides.** Whether a task is accepted is decided only by running queries and comparing what they return. No model's opinion of a task accepts or rejects it.
- **The hard checks cannot be disabled** by any setting or flag.
- **Fail closed.** A check that cannot be carried out counts as failed.
- **Read-only.** Nothing is ever written to a connected database. (`dev_tools/seed_postgres.py` fills a development database of made-up data, and the demo database of Docker Compose's `demo` profile, and `dev_tools/make_sample.py` writes the sample SQLite file in `examples/`; neither is the engine, and both take their rows from `dev_tools/shop_data.py`.)
- **What is validated is what is packaged.** The expected result is the stored SQL's output, never a model's statement of it.
- **A solver never sees the reference SQL or the expected result.** When solvers are scored, none is shown a task's tables either.
- **A run is two steps,** `propose` and `pipeline.work_task`, so that it can be stored as it goes, stopped and carried on. `pipeline.run` is the two in a loop; do not put logic there that the steps need.
- **A task the author gave no usable answer for is "not written",** never "rejected by the checks": no check ran.
- **A failure of solver agreement is never repaired.** Rewording a question until the solvers agree fits the task to the solvers.
- **Say what a check proves.** Solver agreement is evidence that a question is answerable and unambiguous, not proof that the SQL is right. Never call a task "correct" on the checks alone.
- **Task outlines come from the graph, by code.** A model words a task; it does not choose its joins.
- **Only trusted joins make tasks:** declared, confirmed, recorded, or inferred above the confidence floor. A rejected join is never used. `graph/store.py`'s `usable_join` is the one place that rule is written; do not write it again.
- **Whether a decision is in the graph is read from the build's snapshot, never judged from the graph** (`dal/decisions.py`). A page shows a person's decision at once and the graph's own `usable` beside it; do not make one overwrite the other.
- **The engine stores no decisions.** What a person decided is handed to each build (`graph/decisions.py`) and applied by it. A column that is personal data or excluded is `off_limits`: use that, not the two checks.
- **A package is read only through `utils/task_package.py`,** which checks it first. Only accepted tasks are packaged. In the application only the reader opens one, named by three ids taken from the task's record; what it answers is in `utils/package_view.py`, which carries no check's data.
- **A task is returned even when its package or its graph cannot be read,** with what is missing and why.
- **Every download of tasks writes an audit entry.** An archive holds reference SQL and result rows. An audit entry says how long a note was, never what it said.
- **What a person recorded outranks what was inferred**, and survives a rebuild.
- **A workspace a person is not in answers "not found",** exactly as one that does not exist. Every route under a workspace goes through `server/access.py`.
- **An invitation's token is stored only as a hash, returned once inside a link, and sent only in a request's body.** The link puts it after `#`. Every token that cannot be used answers the same, and such attempts are counted with failed sign-ins (`server/invitations.py`). An invitation is for the address it names.
- **Asking for a link by email answers the same for every address and only records the request** (`server/email_links.py`). What is sent, a link, a note or nothing, is decided by the worker (`workers/email_links.py`), which makes the token, keeps its hash and puts the token in the mail and nowhere else. A link is used once, the token after `#`, sent only in a request's body; every unusable token answers the same and is counted with failed sign-ins. A mail holds nothing the person who asked wrote. Only the short-jobs worker is given the mail server's password, and mail goes only over TLS. Sign-up and links are off unless turned on.
- **"Try the demo" signs in with no password, and fails closed** (`server/demo.py`): only while the demo account owns no workspace, is in one, and every one it is in has a ceiling on spending. A ceiling is set only by the admin command; a workspace made by signing up starts with one.
- **A workspace always has an owner.** The rule is in `server/people.py` and nowhere else; the admin command and the routes both call it. Changing a role never adds a person.
- **Every change in a workspace adds its audit entry in the same transaction.** The audit log is never updated or deleted; the database refuses both. Owners read it; a new action's name must start as one of the kinds in `server/audit.py`, and a test names them all.
- **No response has a field for a secret.** A session token is stored only as a hash; a password is never an argument, a log line or an error.
- **A connection's password is stored only sealed** (`utils/sealing.py`), with a public key. Only the worker has the private key; it is never given to the API, and nothing outside `workers/` opens a secret.
- **A database address from a user is checked when saved and again before use** (`utils/addresses.py`), and the worker connects to the address it checked, not to the name. The application never offers SQLite.
- **The API sends a job by name with a record's id, and nothing else** (`server/jobs.py`, `utils/jobs.py`). No secret and no customer data passes through the queue. The API never imports `workers`.
- **A connection's graph is its latest build that succeeded.** A build writes to a folder of its own (`workers/stores.py`) and becomes the graph in the one write that marks it succeeded. Nothing is removed from disk without its path being checked to lie inside the data directory.
- **The API never opens a graph store.** It asks the reader (`workers/reader.py`), which has the stores read-only and nothing else, and which answers only a request carrying its token. What the two exchange is in `utils/graph_view.py`. A table or a column named by a caller is checked against the graph, never put in a path.
- **A Relate connection is used only on the thread that opened it.** The reader keeps one thread for every store; do not query a store from a request's thread.
- **A run is stored as it goes and never decided twice.** Its proposals are kept once, each task once (`dal/runs.py`). A run not heard from is interrupted, not failed: it keeps its place and is carried on from what is stored. A package is on disk before its task says accepted.
- **A run starts only from a graph that is what the workspace decided:** no decisions waiting, built with the personal-data settings as they are (`server/runs.py`, `readiness`). The start route refuses for the reason readiness gives; do not add a second rule.
- **No run route returns a result row or a package's path.** What a model wrote is returned as text.
- **Every Celery job is declared `shared=False`.**
- **An accepted task and its run's row are written together** (`dal/tasks.py`, `record_accepted`). Only accepted tasks are tasks.
- **An evaluation is stored as it goes and never decided twice** (`dal/evaluations.py`): a task's standing once, each attempt once. A task whose reference SQL no longer returns its recorded result is not judged, and is left out of every figure. A solver's rows are compared and never stored. A figure is "solved n of m judged", never a model's accuracy.
- **Two evaluations are compared only when both finished and both are of one version,** over the tasks judged in both (`server/evaluations.py`). No evaluation route returns a result row or reference SQL; `evaluation.json` holds neither.
- **Whether a graph is what the workspace decided is one function** (`server/runs.py`, `graph_not_as_decided`); a run and an evaluation both start by it.
- **Nothing of a package but its question reaches a solver's model** (`workers/evaluations.py`). A version is evaluated whole or not at all: a package missing or altered fails it before any model is asked. A model that gives no answer three times running fails the evaluation; it is never given a score of nothing.
- **An evaluation is two steps,** `evaluate.still_answers` and `evaluate.attempt`; `evaluate.evaluate` is the loop and holds no logic the steps need.
- **A task is stale only when its reference SQL no longer returns its recorded result,** or can no longer be run (`engine/recheck.py`, the one step that says so). A table that changed is reported, and makes no task stale. A check that could not be made is "not checked", never "stale". No row is kept by a check.
- **A check of tasks' data runs on the builder and asks no model** (`workers/data_checks.py`). A database that cannot be reached fails the check and changes no task's standing; a task that could not be checked is never called stale. A build that succeeds is followed by a check; the build stands whatever becomes of it.
- **Re-validating is an edit that changes nothing** (`server/task_edits.py`, `revalidate`): the same title, question and SQL through the nine checks, only for a task known to be stale. What it makes is recorded as re-validated, never as edited by a person, and waits for review.
- **A revision's data standing is its latest check that learned something** (`dal/data_checks.py`); every check is kept. A set holding a task known to be stale does not freeze; one never checked does (`dal/task_sets.py`).
- **A person's edit is checked as a generated task is, and is two steps,** `edit.check` and `edit.package` (`engine/edit.py`): the nine hard checks, none skipped, nothing repaired. The outline stands only while the SQL still is it, and only the outline check says so; an edit beyond it has no outline and its shape and difficulty are "not measured", never the old figures.
- **An edit is submitted only when a run could start from the same graph** (`server/task_edits.py`, `readiness`, which calls `graph_not_as_decided`), and its record is given its graph and models then. The submit route refuses for the reason readiness gives. An audit entry of an edit says how long its title, question and SQL were, never what they said.
- **An edit's package is on disk before its revision is recorded** (`workers/edits.py`), and one written for an edit that made no revision is removed. An edit is checked with the graph and the models its record names; it is not carried on. Nothing of it but its question reaches the solver's model.
- **A revision is never changed, and an edit is decided once** (`dal/task_edits.py`). A passed edit becomes a revision only if the revision it started from is still current. Restoring moves what is current and adds no revision. A task's title, shape, difficulty and tables are its current revision's; only that module moves them. An edit keeps each check's sentence, never its data.
- **An export of a version names no person, no note and no connection** (`server/task_sets.py`, `export`): the `db_id` is the one name in it. Every package is checked against the version's record first, as for a download, and every export writes an audit entry saying what was left out.
- **An export is made by one module** (`utils/export_records.py`), for the command line and the application alike. What is left out is absent, never empty; an export without results holds no hash of one. Its description of the tables (`engine/export.py`) holds no stored value. The formats are benchmarks' record shapes and are never called their benchmarks.
- **A frozen version is never changed.** It points at task revisions and records a hash of each task's question, SQL and result (`utils/task_package.py`, `content_hash`); a trigger refuses to update it. A download checks every package against that hash and fails whole if one is missing or altered: nothing is left out of a version.
- **A task set holds approved tasks of one connection.** The rules are in `dal/task_sets.py` and nowhere else. A set is a working list; only a frozen version of one is measured on.
- **Review is a person's decision on a named revision, and nothing more.** It never changes whether a task is valid, and no model takes part. A task is waiting, approved or rejected in review; an approved task is never called correct.
- **What was spent is a ledger** (`dal/cost.py`). A usage line is costed when written, at the price in force, and keeps it; lines and prices are added and never changed, and the database refuses. A model with no price has a cost that is not known, never nothing; a total says what is not in it. Whether a limit stops work is one function, `refusal`, and it fails closed.
- **A job counts what it asked as it goes, and asks before each task whether the limit stops it** (`workers/spending.py`). A run or an evaluation at the limit ends as "stopped", never "cancelled" or "failed", keeping what it decided; nothing carries it on by itself. An edit is one task and is not stopped.
- **Work that asks a model is refused at the limit by the readiness it already starts by** (a run's, an evaluation's, an edit's), which ends with `server/cost.py` `stops`; do not add a second rule. Carrying on stopped work asks it again. Amounts leave the API as text; token counts are named `sent` and `received`, since no response field may have "token" in its name.
- **In production a service refuses to start on an unsafe configuration, and says every reason** (`utils/production.py`; the API's findings in `server/production.py`, the workers' and the reader's in `workers/production.py`). Development is not checked. No finding holds a secret's value or any part of one; a test puts a marker in each secret and looks for it. A new setting that can be unsafe gets a finding there.
- **A backup is the platform database and the volume, never `deploy/.env`** (`deploy/backup.sh`); a restore is only into an installation that holds nothing, and checks the backup before it writes (`deploy/restore.sh`). Whether an installation's data is whole is one check (`workers/verify_data.py`): it writes nothing and quotes nothing of a package or a graph.
- **Failed sign-ins are limited for an email address from one caller's address,** with a higher limit for the email from anywhere and one for the address (`server/identity.py`, `recent_failures`); counted for the email alone, anyone could keep a known person out. Attempts that share an email or an address take turns (`one_at_a_time`), so that requests sent together are counted.
- **Every route under a workspace is walked by a test** (`server/tests/test_every_route.py`): a new route that changes something is named there as an owner's or an editor's, or the test fails. A download is given only with the application's own header (`server/deps.py`), since it is a GET that writes an audit entry. A number in a path is read by `server/errors.py` `path_number`.
- **Removing a person, or making an owner something else, withdraws the invitations they made** (`server/people.py`). In production the API serves no description of itself, and the web application refuses to start told that no proxy is in front.
- **What a task's SQL may be is decided in `engine/sql.py` and nowhere else:** `parse` (one statement, not too long or deep, no `/*!` or `/*+`), `not_read_only` (a SELECT, nothing that writes, and only functions on the allow-list: those the parser knows, less a few, plus `_ALLOWED_BY_NAME`), and `beyond_the_scope` (the scope's tables by their own names, a `WITH` name only where it can be seen, no column that is off limits, by name, by a star or as a whole row). Reference SQL and a solver's SQL go through the same three. A new function is allowed by adding it to the list with a test, never by loosening the rule.
- **A connector passes on nothing a database said about a value** (`connectors/base.py`, `on_a_value`): a failed query's sentence is kept, shown and given back to a model.
- **A person's decision that a column is off limits holds from when it is made,** not from the next build: the application gives none of its values (`server/routes/graph.py`, `Overlay.off_limits_now`). An evaluation hides marked columns' names when the workspace says so, as a run and an edit do.
- **A query's rows are read as they are asked for,** never all received first (the connectors' `run`). A failed connection's sentence names no address and quotes nothing that answered. The web server's line for a request is kept without its query (`utils/logs.py`).
- **Each service is given only the secrets it uses,** and drops every kernel privilege (`deploy/docker-compose.yml`). The platform's database, the queue and the reader are on a network with no route out that the web application is not on. Only the API has the reader's token.
- **CI audits the dependencies** (`pip-audit`, `npm audit`) on every push and weekly. A vulnerability found fails the build; it is mended by updating, or named with the reason it cannot be reached.
- **The services connect to the platform database as an account of their own, which owns nothing and is no superuser** (`dal/accounts.py`). Only the migration and a restore use the tables' owner. The migration gives the account its rights on every table after every upgrade; a new table needs nothing more. The audit log, the usage lines and the prices are added to only. Production refuses a service connected as the owner or a superuser.
- **Everything a caller, a database or a model can make the installation do is bounded** (docs/SECURITY_REVIEW.md, area 11): a request's body (2 MiB, `server/limits.py` and the forwarder), passwords checked at once (4) and attempts that do not wait their turn (`server/identity.py`), connections in a workspace (50), conditions checked one by one (40), a result's characters (a million, `connectors/base.py`), a model's reply (a megabyte), joins proposed from shared values (5,000). A PostgreSQL that stops answering is cut from this side. A pattern applied to text a database, a model or a person wrote is timed on a long hostile input in its tests. A new loop over such text gets a bound, or a test that times it.
- **Only the runner is given the models' settings.** It writes their names, and the names of the models each provider offers, to the platform database; no address or key leaves its environment. A workspace chooses among those names and brings no endpoint or key of its own.
- **Run defaults are what the start form begins with, and nothing more.** No setting reaches the checks or the limits on queries.
- **A run uses the models it was started with** (`run.asked["models"]`, `workers/runs.py` `clients_of`). One that cannot be set up fails the run; no other model does its work.
- **"Keep everything on this installation" is checked before anything is written, and again when a run starts** (`server/model_settings.py`). A provider the runner has not reported is not taken as local.
- **A running build says it is alive; nothing infers it.** The builder marks the record from a thread of its own. A build's progress and age are never used as the sign of life.
- **A job's record is the truth.** A test is started, claimed and finished through `dal/connection_tests.py`, each a conditional write; nothing depends on a clean-up having run.
- **The browser talks only to the frontend's own origin.** `/api` is forwarded by `frontend/src/app/api/[...path]/route.ts`; the frontend is run with `frontend/server.mjs`, never `next start`, because only there is a caller's real address known.
- **The frontend's API types are generated,** never written by hand; text from the server is rendered as text.
- **Graphs, tasks and results are customer data.**
- **The defaults for personal data are in `utils/personal_data.py`** and nowhere else; the engine and the platform both read them. A build uses a workspace's settings as they stand when it is taken up.
- **Columns marked as personal data stay out:** their values are never indexed, sent to a model or used in a task. Marking is by fixed rules, never a model.
- **Nothing database-specific outside a connector; nothing schema-specific anywhere.** That includes reading a driver's error: a connector says why it failed (`errors.Failure`), and nothing else looks at the words.
- **A connection is encrypted or plain as its settings say,** never whichever a driver would have chosen. Whether an account can write is read from its rights; a write is never attempted to find out.
- **Never invent figures.** An unknown value is shown as unknown.
- **No code is copied from other projects.** Ideas and practices are reused; code is written fresh here.

## Structure (intended)

```
graph_task_factory/
├── engine/      connectors, graph, stages, checks, solvers, llm, cli
├── server/      API
├── dal/         database models
├── workers/     background jobs that call the engine
└── utils/       shared helpers
frontend/  alembic/  deploy/  docs/
```

Import rules: `engine` imports only `utils`; `dal` imports only `utils`; `server` imports `dal` and `utils`, never `engine` or `workers`; `workers` imports `engine`, `dal` and `utils`. A test enforces this; do not weaken it.

One module per check under `engine/checks/`, each returning a structured result (name, passed, detail, data). `checks.HARD_CHECKS` is the list of nine and the order they run in, ending with solver agreement, the only one that calls a model; it is a tuple in the code and no setting changes it. `engine/solvers/run.py` is the only place a solver's SQL is checked and run. `engine/sql.py` is the only module that parses SQL, and `engine/compare.py` is the only rule for whether two results are the same. There are four agents (designer, author, solver, describer); drawing outlines, duplicate detection, validation, comparison and packaging are plain code on purpose.

## Commands

```bash
uv sync                                                    # install
# The sample in examples/: the made-up shop as SQLite and its graph. A test holds the two together; after changing
# dev_tools/shop_data.py, write both again (remove them first) and commit them, the store's wal/*.log included:
uv run python dev_tools/make_sample.py examples/shop.sqlite && uv run graph-task-factory graph --type sqlite --database examples/shop.sqlite --store examples/shop.store
uv run ruff check . && uv run ruff format --check . && uv run pytest   # what CI runs
uv run graph-task-factory schema --type sqlite --database path/to/file.sqlite --columns
uv run graph-task-factory graph --type sqlite --database path/to/file.sqlite --store path/to/store   # build the graph store
uv run graph-task-factory graph ... --tables orders,customers     # limit the scope
uv run graph-task-factory find --store path/to/store "Mathematics" # every column that holds a value
uv run graph-task-factory joins --store path/to/store --table orders --min 0.8   # joins with their evidence
uv run graph-task-factory models                       # does each role's model answer? reads .env here
uv run graph-task-factory propose --store path/to/store --count 12 --no-designer   # draw task outlines, no model
DEFAULT_PROVIDER=ollama uv run graph-task-factory propose --store path/to/store    # ...and have the designer word them
# Generate tasks: propose, write, check against the database, repair. Writes runs/<time>/: packages and a report.
DEFAULT_PROVIDER=ollama GTF_DB_PASSWORD=... uv run graph-task-factory run --type mysql --host 127.0.0.1 --port 3307 \
  --database dw --user root --store path/to/store --count 6
DEFAULT_PROVIDER=ollama uv run python dev_tools/probe_roles.py   # which roles a model can do, judged by running its SQL
uv run python dev_tools/measure_store.py 100000        # what a store costs at that many values
uv run graph-task-factory ground --store path/to/store "a question"   # what its words refer to; no model
# Score the three solvers on a run's packages (connection arguments as for `run`):
DEFAULT_PROVIDER=ollama uv run graph-task-factory evaluate runs/<run> --type ... --database ... --store path/to/store
# Export a run's packages as benchmark-style records (--format records|bird|spider, --without-sql, --without-results):
uv run graph-task-factory export runs/<run> --out tasks.zip --store path/to/store
# Check a package again against the database as it is now (add connection arguments as for `run`):
uv run graph-task-factory validate runs/<run>/tasks/<task> --type ... --database ... --store path/to/store --without-solver
# The development database is the local container beaver-mysql (database dw, port 3307).
# Its password is read from the container, never typed or written down:
GTF_DB_PASSWORD="$(docker exec beaver-mysql printenv MYSQL_ROOT_PASSWORD)" \
  uv run graph-task-factory schema --type mysql --host 127.0.0.1 --port 3307 --database dw --user root
# The tests that read that database are opt-in:
GTF_MYSQL_TESTS=1 GTF_MYSQL_HOST=127.0.0.1 GTF_MYSQL_PORT=3307 GTF_MYSQL_DATABASE=dw GTF_MYSQL_USER=root \
  GTF_DB_PASSWORD="$(docker exec beaver-mysql printenv MYSQL_ROOT_PASSWORD)" uv run pytest
# The second development database is the local container gtf-postgres (database shop, port 5433): a made-up
# retail database with declared keys, filled by dev_tools/seed_postgres.py; with make_sample.py, the only tools here that write a database.
GTF_DB_PASSWORD="$(docker exec gtf-postgres printenv POSTGRES_PASSWORD)" \
  uv run graph-task-factory schema --type postgresql --host 127.0.0.1 --port 5433 --database shop --user postgres --plain
# Connections are encrypted unless --plain is given; that container offers no TLS, so every command on it needs --plain.
# Check a connection: does it answer, what can the account read, could it write (read from its rights, never tried):
GTF_DB_PASSWORD="$(docker exec gtf-postgres printenv POSTGRES_PASSWORD)" \
  uv run graph-task-factory test --type postgresql --host 127.0.0.1 --port 5433 --database shop --user postgres --plain
# Its tests are opt-in too. They make and drop a schema of their own:
GTF_POSTGRES_TESTS=1 GTF_POSTGRES_HOST=127.0.0.1 GTF_POSTGRES_PORT=5433 GTF_POSTGRES_DATABASE=shop GTF_POSTGRES_USER=postgres \
  GTF_POSTGRES_PASSWORD="$(docker exec gtf-postgres printenv POSTGRES_PASSWORD)" uv run pytest
```

The platform (API and admin command) has its own PostgreSQL, named by `GTF_DATABASE_URL`, which holds a password and is never written into a tracked file:

```bash
# For development, a database in the gtf-postgres container:
export GTF_DATABASE_URL="postgresql+psycopg://postgres:$(docker exec gtf-postgres printenv POSTGRES_PASSWORD)@127.0.0.1:5433/gtf_platform"
uv run alembic upgrade head                                        # make or update its tables
# The services' own account, as Docker Compose makes it (GTF_SERVICE_DB_ACCOUNT, GTF_SERVICE_DB_PASSWORD); optional here:
GTF_SERVICE_DB_PASSWORD=... uv run python -m graph_task_factory.dal.accounts
uv run gtf-admin create-user --email you@example.com --name "You"  # asks for the password
uv run gtf-admin create-workspace --name Analytics --owner you@example.com
uv run gtf-admin set-password --email you@example.com              # a forgotten password; ends their sessions
uv run gtf-admin set-price --provider litellm --model <name> --sent 2.50 --received 10   # per million tokens; `prices` lists them
uv run gtf-admin set-ceiling --workspace <id> --amount 5   # the most an owner may set the monthly limit to; --none removes it
GTF_DEMO_ACCOUNT=demo@example.com uv run gtf-admin make-demo --owner you@example.com   # the account "Try the demo" signs in as
uv run gtf-admin check-config          # what would stop the API starting with GTF_ENVIRONMENT=production
uv run python -m graph_task_factory.workers.check builder   # the same for worker, builder, runner or reader
uv run gtf-admin new-secret-key        # prints the pair of keys for sealing connection passwords; see .env.example
GTF_FORWARDED_HOPS=1 uv run uvicorn --factory graph_task_factory.server.app:create_app --port 8000
# Testing a connection also needs a queue and a worker. The API gets GTF_QUEUE_URL and GTF_SECRETS_PUBLIC_KEY;
# the worker gets those, GTF_DATABASE_URL and GTF_SECRETS_PRIVATE_KEY. Never give the API the private key.
uv run celery -A graph_task_factory.workers.main:app worker --loglevel=info --queues=celery
# Building a graph needs a builder: the same, on the builds queue, with a folder to keep graphs in.
GTF_DATA_DIR=/some/folder uv run celery -A graph_task_factory.workers.main:app worker --queues=builds --concurrency=1
# Generating tasks needs a runner: the same again, on the runs queue, with the models' settings (and only it has them).
GTF_DATA_DIR=/some/folder DEFAULT_PROVIDER=ollama uv run celery -A graph_task_factory.workers.main:app worker --queues=runs --concurrency=1
# Reading a graph in the application needs the reader, on the same folder, with a token the API is also given.
GTF_DATA_DIR=/some/folder GTF_READER_TOKEN=... uv run uvicorn --factory graph_task_factory.workers.reader:create_app --port 8100
# The web application (frontend/), on http://localhost:3000, forwarding /api to GTF_API_URL:
cd frontend && npm ci && npm run dev
cd frontend && npm run lint && npm run typecheck && npm test && npm run build   # what CI runs for it
# All of it in containers (web, API, platform database); see docs/RUNNING.md, and docs/DEPLOYMENT.md for a real installation. deploy/.env holds a password and is untracked.
docker compose -f deploy/docker-compose.yml up --build
# To try it: deploy/.env with fresh secrets (printed never; refused if it exists), and a made-up PostgreSQL to connect to
# as host demo-db, database shop, account reader, password demo-reader (published; production refuses demo-db):
deploy/setup.sh --demo && docker compose -f deploy/docker-compose.yml --profile demo up --build
# ...then the demo's account and workspace, with that connection in it, for "Try the demo" on the sign-in page:
docker compose -f deploy/docker-compose.yml exec api gtf-admin make-demo --owner you@example.com --demo-db
# Back up a Docker Compose installation, and restore one into an installation that holds nothing:
deploy/backup.sh /path/to/a/new/folder
deploy/restore.sh /path/to/the/backup
# Is everything the platform database names on disk, and as frozen? Writes nothing:
docker compose -f deploy/docker-compose.yml exec builder python -m graph_task_factory.workers.verify_data
# After changing a route or a response, make the frontend's types again:
uv run python -m graph_task_factory.server.openapi > frontend/openapi.json && (cd frontend && npm run api:types)
# The platform's tests need a PostgreSQL to make a schema in; without this they are skipped:
GTF_TEST_DATABASE_URL="postgresql+psycopg://postgres:$(docker exec gtf-postgres printenv POSTGRES_PASSWORD)@127.0.0.1:5433/shop" uv run pytest
# One test sends a job through a real queue to a real worker. For it, the local container gtf-redis (port 6390, no password, nothing kept):
GTF_TEST_REDIS_URL=redis://127.0.0.1:6390/0 GTF_TEST_DATABASE_URL=... uv run pytest graph_task_factory/tests
```

Add dependencies with `uv add`, and give each a comment saying why it is there.

## Engineering conventions

- Every module starts with a docstring saying what it is for. Type hints on every signature.
- Comments explain why: the reason for a limit, a threshold or a workaround, with the measurement behind it when there is one.
- A threshold is a named constant with its reason. A guessed one says it is a guess.
- Errors a caller handles are named exception classes.
- Model answers use schemas that forbid unknown fields. An answer is asked for as structured output; where a model can only reply in text, the answer is what stands between the outermost braces of the reply, held to the schema, and nothing else of the reply is used.
- Every setting is an environment variable documented in `.env.example`. The real `.env` is never tracked.
- Dependencies are managed with uv; a pin carries a comment saying why.
- Tests live beside the code, need no model, network or external database by default, and each has a docstring stating its case. Every hard check has a test that passes a valid task and one that fails a task broken in exactly that way. A bug fix comes with a test that fails without it.
- Commits have an imperative subject describing the behaviour change. One logical change per commit and per pull request.

## Model access

Two providers behind the `LLMClient` interface: a LiteLLM proxy (OpenAI-compatible; `LITELLM_BASE_URL`, `LITELLM_API_KEY`) and a local Ollama model (`OLLAMA_BASE_URL`, `LOCAL_LLM_MODEL`, default `qwen3:8b`). Each role (designer, author, solver, describer) names its provider and model; see `docs/TDD.md`, section 5, and `.env.example`.

- **No silent fallback.** A role whose model cannot be reached fails; it is never done by the other provider.
- Request structured output matching a schema and validate it. On the third way of asking, the answer is what stands between the outermost braces of the reply, held to the schema; nothing else of a reply is used.
- Never hard-code a model name, a gateway address or a key, and never write the gateway's address into a tracked file.
- Tests never reach a real model: use the scripted fake for agents, and `httpx.MockTransport` for the clients themselves.
- Only `cli.py` loads `.env`, and only from the folder the command is run in.

## Relate

Relate is new. `docs/reference/relate-notes.md` says what has been tried on it and what is still only read from its documentation. `engine/graph/store.py` is the only module that imports Relate or contains Cypher. Before relying on a Relate feature, check the current documentation at relatedb.ai/docs and try it; record what was found in that page.

## Security

- Never print, log or commit a database password, a model key or the contents of `.env`.
- SQL from a model is parsed and checked before any of it runs, and runs only on the read-only connection.
- A database address or a model endpoint from a user is untrusted input.
- The development database is a local container; its password is read from the container's own environment, never written into a tracked file.
- Run output (`runs/`) holds values and rows from a database: never commit it.
- Do not commit BEAVER data or reference SQL until its licence has been read.
- This repository is public. Do not add private paths, customer names or details of other projects to tracked files.
