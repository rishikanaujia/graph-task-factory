# Graph Task Factory

Turn a database into validated question-and-SQL tasks.

Point it at a database and it produces tasks, each with a question in plain words, reference SQL, the expected result and the evidence of every check it passed, and proves each one by running it. The tasks are then used to measure how well AI models and text-to-SQL systems query that database.

It builds a graph of the database's tables, columns, stored values and joins in [Relate](https://relatedb.ai), Neo4j's embedded graph database, and draws tasks from that graph.

> **Status: the engine's eleven slices are built. Of the platform, sign-in, workspaces and roles are built, with the web application's frame; nothing inside the frame yet.** The engine can connect to a MySQL, PostgreSQL or SQLite database, read-only, read its schema, give each column a role, mark columns that look like personal data, index the values of lookup-like columns in a graph store, infer which columns join, reach models through a LiteLLM proxy or a local Ollama model, draw task outlines from the graph, have a model write each task, check it against the database, and test with solvers that the question leads to the SQL. A task is accepted only when solver runs given just the question return the reference result. That is evidence, not proof, and it has so far been run only with one small local model in every role. What exists and what is next is in [docs/ROADMAP.md](docs/ROADMAP.md); the plan and design are in [docs/](docs/README.md).

## Install

```bash
uv sync
```

Requires Python 3.12 or later.

## Usage

```bash
# Show a database's tables, columns, declared keys and row counts. Needs no model.
export GTF_DB_PASSWORD=...      # or leave unset to be asked; never a command-line argument
uv run graph-task-factory schema --type mysql --host 127.0.0.1 --port 3306 --database sales --user reader

uv run graph-task-factory schema --type sqlite --database path/to/file.sqlite --columns

# Check a connection first: does the database answer, what can the account read, and could it write?
uv run graph-task-factory test --type mysql --host 127.0.0.1 --port 3306 --database sales --user reader
```

A connection to MySQL or PostgreSQL is encrypted, and a server that offers no encryption is refused. For a database on your own machine, add `--plain`. The server's certificate is not checked yet, so encryption stops someone listening and does not prove which server answered.

```bash
# Build the database's graph store and report what is in it: roles, values indexed, what was left out and why.
uv run graph-task-factory graph --type sqlite --database path/to/file.sqlite --store path/to/store

# Every column that holds a value, with the spelling stored in each.
uv run graph-task-factory find --store path/to/store "West"

# The joins the build inferred, with the evidence for each.
uv run graph-task-factory joins --store path/to/store --min 0.8
```

Add `--exact-counts` to count every table instead of using the database's estimates (shown with `~`), and `--json` for output a program can read.

```bash
# Check that the model each agent role is set to use answers. Settings are in .env (see .env.example).
uv run graph-task-factory models
```

```bash
# Generate tasks: propose them from the store, have each written, and run the checks against the database.
uv run graph-task-factory run --type mysql --host 127.0.0.1 --port 3306 --database sales --user reader \
  --store path/to/store --count 6
```

```bash
# Check a task package again against the database as it is now.
uv run graph-task-factory validate runs/<run>/tasks/<task> --type mysql --host 127.0.0.1 --port 3306 \
  --database sales --user reader --store path/to/store --without-solver
```

```bash
# What a question's words refer to in the graph: stored values and their columns, tables, joins. No model.
uv run graph-task-factory ground --store path/to/store "How many orders did enterprise customers place by phone?"

# Score the three built-in solvers on a run's tasks. Each is given only the question.
DEFAULT_PROVIDER=ollama uv run graph-task-factory evaluate runs/<run> --type mysql --host 127.0.0.1 --port 3306 \
  --database sales --user reader --store path/to/store
```

A run writes `runs/<time>/`: one folder per accepted task (question, reference SQL, expected result, evidence) and a report of everything it attempted. `runs/` holds values from your database and is ignored by git. The package format is in [docs/reference/task-package.md](docs/reference/task-package.md).

The connection is read-only: the session is set read-only and every query has a time limit. Use a database account that can only read as well.

## Development

```bash
uv run ruff check . && uv run ruff format --check . && uv run pytest
```

For PostgreSQL, use `--type postgresql`, and `--schema` to read a schema other than `public`.

The tests need no model, network or database server. To also run the tests that read a real MySQL database:

```bash
GTF_MYSQL_TESTS=1 GTF_MYSQL_HOST=127.0.0.1 GTF_MYSQL_PORT=3306 GTF_MYSQL_DATABASE=sales \
GTF_MYSQL_USER=reader GTF_DB_PASSWORD=... uv run pytest
```

And those for PostgreSQL, which make a schema of their own, fill it and drop it, so they need an account that may create one:

```bash
GTF_POSTGRES_TESTS=1 GTF_POSTGRES_HOST=127.0.0.1 GTF_POSTGRES_PORT=5432 GTF_POSTGRES_DATABASE=scratch \
GTF_POSTGRES_USER=owner GTF_POSTGRES_PASSWORD=... uv run pytest
```

Both sets connect without encryption, which a development container does not usually offer; `GTF_MYSQL_TLS=1` or `GTF_POSTGRES_TLS=1` makes them ask for it.

## The platform (in progress)

The web application has its own PostgreSQL, separate from any database you connect the engine to. So far it does sign-in, sessions, workspaces and roles, and shows the application's frame; the sections inside it are not built. Accounts are made with a command, not a sign-up page.

```bash
export GTF_DATABASE_URL=postgresql+psycopg://user:password@host:5432/database
uv run alembic upgrade head
uv run gtf-admin create-user --email you@example.com --name "You"     # asks for the password
uv run gtf-admin create-workspace --name Analytics --owner you@example.com
GTF_FORWARDED_HOPS=1 uv run uvicorn --factory graph_task_factory.server.app:create_app --port 8000

# In another terminal: the web application, on http://localhost:3000
cd frontend && npm ci && npm run dev
```

The frontend forwards `/api` to the API at `GTF_API_URL` (default `http://127.0.0.1:8000`). Open it at the address in `GTF_PUBLIC_ORIGIN` (default `http://localhost:3000`): a request that changes something is refused from any other origin.

Or all of it with Docker Compose: see [docs/RUNNING.md](docs/RUNNING.md) to try it on your own machine, and [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) for an installation other people use. Its design is in [docs/platform/P1.md](docs/platform/P1.md), and its settings are in `.env.example`.

## Licence

Apache License 2.0: see [LICENSE](LICENSE) and [NOTICE](NOTICE).
