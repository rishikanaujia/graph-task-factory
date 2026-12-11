# Graph Task Factory

**Point it at a database and get validated question-and-SQL tasks, drawn from a graph of the database in [Relate](https://relatedb.ai) by Neo4j.**

Each task is a question in plain words, its reference SQL, the expected result, and the evidence of every check it passed. The tasks measure how well AI models and text-to-SQL systems query *your* database, not a public benchmark that models may have been trained on.

> Built for the Relate by Neo4j Hackathon ("Context, Connected"), from 7 December 2026. See [Built for the hackathon](#built-for-the-hackathon) for what was used and how.

## Why

Teams putting an AI model in front of a database have no way to know how often its answers are right *on that database*. Public text-to-SQL benchmarks are public: models are trained on them, and their databases look nothing like a company's. Writing questions and reference SQL by hand is slow, and a wrong reference makes every score wrong. The details are in [docs/PROBLEM_STATEMENT.md](docs/PROBLEM_STATEMENT.md).

## How it works

```
database ──read-only──▶ graph in Relate ──code draws──▶ task outline ──models word──▶ question + SQL
                         tables, columns,                tables, joins,                    │
                         stored values,                  filters on real                   ▼
                         joins with evidence             stored values         nine checks, decided by
                                                                               running queries ──▶ accepted task
```

1. **Build a graph of the database in Relate.** Tables, columns and their roles; the values stored in lookup-like columns; and the joins between tables, declared or inferred, each with its evidence (how many values match, which side is unique). Many real databases declare no keys at all; the joins are found anyway.
2. **Draw task outlines from the graph, by code.** Which tables, which joins, which stored value to filter on, what to return, and how hard it is. A model never chooses a join: an outline uses only joins the graph trusts, and walks them from the many side to the unique side, so a total is never inflated.
3. **Have models word the task and write its SQL.** The author is shown the stored spelling of every value (`'Electrical Eng & Computer Sci'`, not "EECS").
4. **Accept a task only if it passes nine checks, decided by running queries:**

   | Check | What it proves |
   |---|---|
   | SQL is one read-only query | A single SELECT, using only allowed functions |
   | Question has no solution in it | No table name, column name or SQL in the question |
   | SQL uses only the scope | Only the chosen tables; no column marked as personal data |
   | SQL follows the outline | The outline's tables and filters |
   | Joins are sound | Every join is one the graph trusts |
   | Result is meaningful | Rows, and no column left empty |
   | Result is stable | The same rows across three runs |
   | Every clause matters | Removing any filter changes the result |
   | Solvers agree | Three solver runs, **given only the question**, return the reference result |

   *Models propose; execution decides.* No model's opinion accepts a task, and no setting turns a check off. Solver agreement is evidence that a question is answerable and has one reading, not proof that the SQL is right, so an accepted task then waits for a person's review.
5. **Use the tasks.** Review them, collect them into sets, freeze a version, evaluate models on it, check it again when the data changes, and export it as benchmark-style records.

## How Relate is used

The graph is the product's map of a database, and every step after the build reads it. Relate runs embedded, inside the Python process, in **directory mode**: each build writes a store of its own as a directory, and a connection's graph is its latest build that succeeded, so a failed build never replaces a good graph. The sample's store is in the repository at `examples/shop.store/`.

```
(:Source)-[:HAS_TABLE]->(:Table)-[:HAS_COLUMN]->(:Column)-[:HAS_VALUE {stored, rows}]->(:Value)
(:Column)-[:JOINS {origin, status, evidence, confidence, cardinality, overlap_from, overlap_to, ...}]->(:Column)
(:Note)-[:ABOUT]->(:Table)
```

| Where | What the graph answers |
|---|---|
| Drawing outlines | Which tables connect through trusted joins, which stored values a filter can use, and how many columns hold a value (one measure of difficulty) |
| Writing tasks | The stored spelling of the values in an outline |
| Grounding a solver | Which columns hold the words of a question (a full-text index over stored values), and the tables around them along trusted joins |
| Checking | Whether the SQL stays in scope and uses only trusted joins |
| The web application | The graph pages: tables, joins with their evidence, "find a value" |

On the data warehouse of the BEAVER benchmark (97 tables, 1,530 columns, **no declared keys**), a build indexed 168,776 distinct values and inferred 1,124 joins, 529 of them strong enough to make tasks from. Asked where a value lives, the graph agreed with counts made by hand in the database: `Provost Area` in 11 columns, `Electrical Eng & Computer Sci` in 18. More in [docs/ROADMAP.md](docs/ROADMAP.md) and [docs/reference/relate-notes.md](docs/reference/relate-notes.md).

## Try it in five minutes, with no model and no server

Requires Python 3.12 and [uv](https://docs.astral.sh/uv/). The repository ships a sample: a made-up outdoor-gear shop as one SQLite file (`examples/shop.sqlite`: 10 tables and views, 6,000 orders), and its graph already built (`examples/shop.store`). Run these from the repository's root: a store remembers the database it was built from, by the path it was given.

```bash
uv sync

# Where is a value stored? One lookup in the graph.
uv run graph-task-factory find --store examples/shop.store "Gold"

# The joins of a table, each with its evidence.
uv run graph-task-factory joins --store examples/shop.store --table orders

# What do a question's words refer to? Stored values, their columns, the joins between them.
uv run graph-task-factory ground --store examples/shop.store "How many orders did Club Member customers place by Phone in Scotland?"

# Draw task outlines from the graph, by code.
uv run graph-task-factory propose --store examples/shop.store --count 5 --no-designer

# Build a graph yourself (about a second):
uv run graph-task-factory graph --type sqlite --database examples/shop.sqlite --store /tmp/shop.store
```

## Generate tasks (needs a model)

Copy `.env.example` to `.env` and choose one:

- **Any OpenAI-compatible API, with your own key:** `LITELLM_BASE_URL=https://api.openai.com/v1`, `LITELLM_API_KEY=<your key>`, `LITELLM_DEFAULT_MODEL=gpt-4o-mini` (or another model). The settings are named for a LiteLLM proxy, which speaks the same API.
- **A local model with [Ollama](https://ollama.com):** `DEFAULT_PROVIDER=ollama`, after `ollama pull qwen3:8b`. Nothing leaves your machine.

Each role (designer, author, solver, describer) can name its own provider and model; see `.env.example`. A role whose model cannot be reached fails; its work is never done by another model.

```bash
# Does each role's model answer?
uv run graph-task-factory models

# Generate tasks: propose, write, check against the database. Writes runs/<time>/: a package per accepted task, and a report.
uv run graph-task-factory run --type sqlite --database examples/shop.sqlite --store examples/shop.store --count 6

# Score the three built-in solvers on what a run accepted. Each is given only the question.
uv run graph-task-factory evaluate runs/<run> --type sqlite --database examples/shop.sqlite --store examples/shop.store

# Export a run's tasks as benchmark-style records (--format records|bird|spider):
uv run graph-task-factory export runs/<run> --out tasks.zip --store examples/shop.store
```

MySQL and PostgreSQL work the same way (`--type mysql|postgresql --host ... --database ... --user ...`, with the password in `GTF_DB_PASSWORD`). Connections are read-only, and encrypted unless `--plain` is given.

## The web platform

The same engine, for a team: workspaces and roles; connections whose passwords are stored sealed; graph builds; decisions on joins and personal data; runs that can be stopped and carried on; review; task sets and frozen versions; evaluations and their comparison; checks of tasks against changed data; cost limits; and an audit log. It runs with Docker Compose as nine services, and connects to MySQL and PostgreSQL databases. See [docs/RUNNING.md](docs/RUNNING.md).

```bash
cp deploy/.env.example deploy/.env    # then follow docs/RUNNING.md: passwords, a token and a key pair
docker compose -f deploy/docker-compose.yml up --build
```

Running it for other people (TLS, backups, upgrades) is in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md), and what a security review of it found is in [docs/SECURITY_REVIEW.md](docs/SECURITY_REVIEW.md).

## What was measured

| What | Result |
|---|---|
| Graph of the BEAVER warehouse | 97 tables and no declared keys: 1,124 joins inferred, 529 strong; built in 44 seconds |
| Values in BEAVER's hand-written questions | Found by the graph in the columns their reference SQL uses |
| A run on 16 BEAVER tables with a small local model (`qwen3:8b` in every role) | 10 proposed: 3 accepted, 2 ambiguous, 3 unsolved, 2 refused by the checks |
| Why tasks were refused | Read one by one, each reason held: a reference that repeated rows, two readings of "how many", a code that stands for "none" |

The local model is small, so many of its tasks fail the solvers. That is the checks at work: a task is kept only when solvers given just its question return the same rows. A stronger model has more of its tasks accepted.

## Built for the hackathon

- **Started** on 7 December 2026, inside the contest; no code existed before. The web application follows the look of a design template the owner made earlier, reworded for databases.
- **Relate capabilities used:** embedded use from Python (`relate-db` 1.5), Cypher, uniqueness constraints, a full-text index over stored values, and a store per build.
- **Third-party tools:** Python, SQLAlchemy, sqlglot, FastAPI, Celery and Redis, PostgreSQL, Next.js and React, Docker Compose; models through Ollama or any OpenAI-compatible API.
- **AI use:** the code, tests and documentation were written by Claude Code (Anthropic) working under the owner's direction. The owner set the goals, agreed every design decision before it was built, and reviewed each change. Each change carries tests; there are more than 1,300.
- **Benchmark data:** the development database is from BEAVER (Chen et al., *BEAVER: an enterprise benchmark for text-to-SQL*, arXiv:2409.02038). Its data is not included here; [docs/reference/beaver-questions.md](docs/reference/beaver-questions.md) says what is.

## Documentation

| Question | Document |
|---|---|
| What problem, and why? | [docs/PROBLEM_STATEMENT.md](docs/PROBLEM_STATEMENT.md) |
| What is the product? | [docs/PRODUCT_PLAN.md](docs/PRODUCT_PLAN.md) |
| What must it do? | [docs/SRS.md](docs/SRS.md) |
| How does the engine work? | [docs/DESIGN.md](docs/DESIGN.md) |
| How is it built? | [docs/TDD.md](docs/TDD.md) |
| What is built, and what is next? | [docs/ROADMAP.md](docs/ROADMAP.md) |
| What does a task look like on disk? | [docs/reference/task-package.md](docs/reference/task-package.md) |

## Development

```bash
uv run ruff check . && uv run ruff format --check . && uv run pytest
cd frontend && npm ci && npm run lint && npm run typecheck && npm test && npm run build
```

The tests need no model, network or database server. Those that read a real MySQL or PostgreSQL database, or need the platform's own PostgreSQL, are opt-in; [CLAUDE.md](CLAUDE.md) lists the commands. The sample is made by `uv run python dev_tools/make_sample.py examples/shop.sqlite`, and its graph by the `graph` command above.

## Licence

Apache License 2.0: see [LICENSE](LICENSE) and [NOTICE](NOTICE).
