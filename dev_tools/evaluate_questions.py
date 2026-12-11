"""Score the built-in solvers on hand-written questions that come with reference SQL.

`graph-task-factory evaluate` scores solvers on task packages. This does the
same for questions that are not packages: a JSON file of questions, each with
the SQL that answers it. Each reference SQL is checked to be one read-only
query and run to get the expected result; a question whose reference does not
run, or returns too much to compare, is left out and said so.

The file is a list of objects, or an object with a `questions` list. Each has
an `id`, a `question`, and its SQL under `sql` or `gold_sql`.

    DEFAULT_PROVIDER=ollama GTF_DB_PASSWORD=... uv run python dev_tools/evaluate_questions.py questions.json \\
        --ids a,b,c --type mysql --host 127.0.0.1 --port 3307 --database dw --user root --store path/to/store

Not part of the engine. Question files from a benchmark are not kept in this repository.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from dotenv import load_dotenv
from pydantic import SecretStr

from graph_task_factory.engine import sql
from graph_task_factory.engine.config import ModelSettings
from graph_task_factory.engine.connectors import connect
from graph_task_factory.engine.errors import EngineError
from graph_task_factory.engine.evaluate import MAX_ROWS, Case, evaluate
from graph_task_factory.engine.graph import GraphStore
from graph_task_factory.engine.llm.base import Role
from graph_task_factory.engine.llm.roles import client_for
from graph_task_factory.engine.models import ConnectionSettings, DatabaseType
from graph_task_factory.engine.solvers import SolverKind


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("questions", type=Path)
    parser.add_argument("--ids", default="", help="Only these ids, separated by commas")
    parser.add_argument("--type", required=True, choices=[t.value for t in DatabaseType])
    parser.add_argument("--database", required=True)
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--user", default=None)
    parser.add_argument("--plain", action="store_true", help="Do not encrypt the connection")
    parser.add_argument("--store", required=True, type=Path)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    data = json.loads(args.questions.read_text())
    entries = data["questions"] if isinstance(data, dict) else data
    wanted = [i for i in args.ids.split(",") if i]
    if wanted:
        entries = [e for e in entries if e["id"] in wanted]
    load_dotenv(Path.cwd() / ".env", override=False)
    settings = ModelSettings.from_env(os.environ)
    solver = client_for(settings.for_role(Role.SOLVER), settings)
    database_type = DatabaseType(args.type)
    password = os.environ.get("GTF_DB_PASSWORD")
    connection = ConnectionSettings(
        type=database_type,
        database=args.database,
        host=args.host,
        port=args.port,
        user=args.user,
        password=SecretStr(password or ""),
        encrypted=not args.plain,
    )
    with GraphStore.open(args.store) as store, connect(connection) as connector:
        cases = []
        for e in entries:
            reference = (e.get("sql") or e.get("gold_sql") or "").strip().rstrip(";")
            try:
                parsed = sql.parse(reference, database_type)
                if reason := sql.not_read_only(parsed):
                    raise EngineError(reason)
                expected = connector.run(reference, MAX_ROWS)
            except EngineError as error:
                print(f"{e['id']}: left out, its reference SQL cannot be used: {str(error)[:120]}")
                continue
            if expected.truncated:
                print(f"{e['id']}: left out, its reference returns more than {MAX_ROWS} rows")
                continue
            cases.append(Case(e["id"], e["question"], expected, tuple(sorted(sql.tables_used(parsed)))))
        outcome = evaluate(cases, store, connector, solver)
    print(f"{len(cases)} questions; solver model {solver.provider} {solver.model}.")
    for kind in SolverKind:
        mine = [a for a in outcome.attempts if a.solver == kind.value]
        print(
            f"  {kind.value:<19} solved {sum(a.solved for a in mine)} of {len(cases)}; "
            f"shown the reference's tables for {sum(bool(a.covered) for a in mine)}"
        )
    for a in outcome.attempts:
        print(f"{a.case:<10} {a.solver:<19} {'solved' if a.solved else 'not solved'}: {a.outcome[:100]}")
    if args.out:
        args.out.write_text(json.dumps(outcome.as_data(), indent=2, default=str) + "\n")


if __name__ == "__main__":
    main()
