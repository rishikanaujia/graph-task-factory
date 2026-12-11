# The task package

**Status: built in slice E9, 7 December 2026. Read and written only by `graph_task_factory/utils/task_package.py`.**

One accepted task is one folder. Everything needed to understand the task, re-check it and give it to a solver is inside.

```
runs/<run>/
├── report.md              the run, for people
├── report.json            the run, for programs
└── tasks/
    └── 001-<short-title>/
        ├── question.md        what the solver is given
        ├── task.toml          identity, scope, snapshot, facets, comparison rule
        ├── solution/
        │   └── query.sql      the reference SQL
        ├── expected/
        │   ├── result.json    the rows the reference SQL returned
        │   └── result.sha256  a hash of the result in its compared form
        └── evidence.json      every check, every attempt, every solver run
```

## What each file holds

**`question.md`** The question in plain words. Nothing else. It contains no table name, column name or SQL.

**`task.toml`**

| Field | Meaning |
|---|---|
| `format` | The package format, 1. A package of another format is refused |
| `id`, `title` | Identity: the run and the task's number in it. The title is the designer's |
| `shape` | filter, join, aggregate or ranking |
| `dialect` | The database type the reference SQL is written for |
| `snapshot` | The id of the scope's snapshot when the task was validated |
| `[[tables]]` | Each table the reference SQL reads, with its state then: `rows`, `checksum` where one was taken, and `signature`, a hash of its columns |
| `[facets]` | Joins, value ambiguity, whether a filtered value is stored as a code, and the difficulty read from those |
| `[compare]` | The comparison rule, in words, so the package can be read without the code that made it |
| `[provenance]` | That it was generated, which run, the database, the intent, the outline's signature, and the designer, author and solver models with what the solver was shown |. For a task a person edited (`origin = "edited"`): the package it was edited from, whether its SQL left its outline, how many edits the checks refused before it and how many of those by solver agreement, the database, and the solver

**`solution/query.sql`** One read-only statement.

**`expected/result.json`** Column names and rows as the reference SQL returned them on the snapshot, in the form results are compared in: numbers rounded to six places, dates as text. It is produced by running `query.sql`, never taken from a model. A result above the size cap is not packaged: the task is rejected.

**`expected/result.sha256`** A hash of those rows, sorted, with the number of columns. A package whose result does not match its hash is refused when read.

**`evidence.json`** For each hard check and each advisory check: its name, whether it passed, a sentence of detail, and its data. For solver agreement, every solver run: the model's name, the SQL it wrote, whether its result matched, and which tables the solver was shown. Each authoring attempt with the check that refused it and why. The outline the task was drawn from, so the checks can be run again; none for a task a person edited beyond its outline, whose shape and difficulty are then "not measured". Model names; never an endpoint or a key. Token counts are not recorded yet.

## A task's content hash

`content_hash` in `utils/task_package.py` is a hash of a task's question, its reference SQL and its expected result's hash together. A frozen version of a task set records it for each task, and a version's download checks every package against it, so that a question or a line of SQL altered after freezing is found as an altered result already is. The evidence and `task.toml` are not in it: they say how a task was made.

## Rules

- **What is validated is what is packaged.** The checks run on the stored `query.sql`, and `result.json` is that query's output.
- **A package is checked before it is read.** One module reads packages, refuses one whose files are missing, malformed or inconsistent, and is used by the command line, the application and exports alike.
- **A solver is given `question.md` and the scope, and nothing from `solution/` or `expected/`.**
- **A package holds customer data.** `result.json`, and often the question, contain values from the connected database.
- **A stale package says so.** When the scope no longer matches `snapshot`, the task is marked stale until re-validated; the files are not changed.

## The run's report

`report.json` and `report.md` sit beside `tasks/`. They hold every task the run attempted, accepted or not: its status (accepted, ambiguous, unsolved, rejected by the checks, not written), its question, each attempt with the check that refused it, and for a task that failed solver agreement, what each solver wrote. Counts by status, by shape and by difficulty, the tables the accepted tasks use, the models, the time and the queries sent to the source.

Only accepted tasks become packages. The others are in the report and are never exported.

## Checking a package again

`graph-task-factory validate <folder>` reads the package, compares each table it reads with its recorded state, runs the checks again and compares the reference SQL's result with the expected one. A table that changed makes the task stale. With `--without-solver` only the checks that need no model run, and solver agreement is reported as not run.

## Not decided

1. Whether a portable snapshot travels inside the package or beside a set of them.
2. The export record's exact fields, which depend on which benchmark formats are targeted first.
3. Whether token counts and cost belong in the evidence.
