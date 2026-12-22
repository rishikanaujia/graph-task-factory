"""The command line.

Eleven commands so far. `models`, `propose`, `run` and `evaluate` use a model, and `validate` does unless told not to:

- `test` checks a connection: whether the database answers, what the account
  can read, and whether it could write;
- `schema` shows what a connector reads from a database: tables, views,
  columns, declared keys and row counts;
- `graph` builds the database's graph store and reports what is in it: the
  schema, each column's role, the values indexed and what was left out;
- `find` shows every column of a store that holds a value;
- `joins` lists a store's joins, declared and inferred, with the evidence for
  each;
- `models` sends one tiny request to the model each agent role is set to use
  and says whether it answered;
- `propose` draws task outlines from a store and has the designer say what a
  person would ask of each. With `--no-designer` it only draws, and needs no
  model;
- `run` generates tasks: it proposes them from a store, has the author write
  each, runs the checks against the database, and writes a package for each
  accepted task and a report of the whole run;
- `validate` checks a package again against the database as it is now;
- `ground` shows what a question's words refer to in a store, found without a model;
- `evaluate` scores the built-in solvers on a folder of packages.

Model settings come from the environment. This is the one place that loads a
`.env` file, and only from the folder the command is run in.

The other commands (docs/TDD.md, section 4) arrive with the slices that build
what they run.

The only place in the engine that prints.
"""

from __future__ import annotations

import argparse
import contextlib
import getpass
import json
import os
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from dotenv import load_dotenv

from graph_task_factory.engine import pipeline
from graph_task_factory.engine.config import ModelSettings
from graph_task_factory.engine.connection_check import Outcome, check_connection
from graph_task_factory.engine.connectors import connect
from graph_task_factory.engine.errors import ConnectorError, EngineError, Failure
from graph_task_factory.engine.evaluate import cases_from_packages, evaluate, package_folders
from graph_task_factory.engine.export import schema_of
from graph_task_factory.engine.graph import BuildOptions, BuildProgress, GraphStore, build_graph
from graph_task_factory.engine.graph.build import FINISHING
from graph_task_factory.engine.llm.base import Role
from graph_task_factory.engine.llm.roles import check_roles, client_for
from graph_task_factory.engine.models import ConnectionSettings, DatabaseType, SchemaInfo
from graph_task_factory.engine.revalidate import revalidate
from graph_task_factory.engine.solvers import SolverKind
from graph_task_factory.engine.solvers.grounding import describe, ground
from graph_task_factory.engine.stages import package as package_stage
from graph_task_factory.engine.stages.outline import Outline, OutlineOptions, Shape, draw_outlines
from graph_task_factory.engine.stages.propose import TRIED_OVERDRAW, propose
from graph_task_factory.engine.stages.trial import Trying, try_outline
from graph_task_factory.engine.stages.validate import scope_from_store
from graph_task_factory.utils import export_records, task_package
from graph_task_factory.utils.task_package import PackageError

# The password is read from here, or asked for. It is never a command-line
# argument: arguments are visible to other users of the machine and are kept in
# shell history (CLI-7).
PASSWORD_ENV = "GTF_DB_PASSWORD"  # noqa: S105 - the name of a variable, not a password

# Exit codes: 0 done, 1 the engine reported a failure, 2 the command was misused.
EXIT_OK, EXIT_FAILED, EXIT_USAGE = 0, 1, 2


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="graph-task-factory", description="Turn a database into validated question-and-SQL tasks."
    )
    commands = parser.add_subparsers(dest="command", required=True)

    schema = commands.add_parser(
        "schema", help="Show the tables, columns and declared keys of a database. Needs no model."
    )
    _connection_arguments(schema)
    schema.add_argument(
        "--exact-counts", action="store_true", help="Count every table's rows instead of using estimates"
    )
    schema.add_argument("--json", action="store_true", help="Print the schema as JSON")
    schema.add_argument("--columns", action="store_true", help="List every column, not only the tables")

    graph = commands.add_parser(
        "graph", help="Build a database's graph store and report what is in it. Needs no model."
    )
    _connection_arguments(graph)
    graph.add_argument(
        "--store",
        required=True,
        type=Path,
        help="Folder to put the graph store in. An existing store is replaced.",
    )
    graph.add_argument("--id", default="", help="Name recorded in the store for this source (default: the database)")
    graph.add_argument(
        "--tables", default="", help="The scope: tables and views to use, separated by commas (default: all)"
    )
    graph.add_argument(
        "--no-personal-data-detection",
        action="store_true",
        help="Skip marking columns that look like personal data. Their values are then indexed.",
    )

    find = commands.add_parser("find", help="Show every column of a graph store that holds a value.")
    find.add_argument("--store", required=True, type=Path)
    find.add_argument("value")

    joins = commands.add_parser("joins", help="List a graph store's joins with the evidence for each.")
    joins.add_argument("--store", required=True, type=Path)
    joins.add_argument("--table", default=None, help="Only joins that touch this table")
    joins.add_argument("--min", type=float, default=0.0, help="Only inferred joins at or above this confidence")

    ground_ = commands.add_parser(
        "ground", help="Show the stored values, tables and joins a question refers to. No model is used."
    )
    ground_.add_argument("--store", required=True, type=Path)
    ground_.add_argument("question")

    test = commands.add_parser(
        "test",
        help="Check a connection: can the database be reached, what can the account read, and could it write.",
    )
    _connection_arguments(test)
    test.add_argument("--json", action="store_true", help="Print what was found as JSON")

    commands.add_parser("models", help="Check that the model each agent role is set to use answers.")

    propose = commands.add_parser(
        "propose", help="Draw task outlines from a graph store and say what a person would ask of each."
    )
    propose.add_argument("--store", required=True, type=Path)
    propose.add_argument("--count", type=int, default=12, help="Proposals wanted (default 12)")
    propose.add_argument("--seed", type=int, default=7, help="The same seed draws the same outlines")
    propose.add_argument(
        "--shapes",
        default="",
        help=f"Shapes to draw, separated by commas: {', '.join(s.value for s in Shape)}",
    )
    propose.add_argument("--max-joins", type=int, default=3)
    propose.add_argument("--max-filters", type=int, default=3, help="Most filters in one outline (default 3)")
    propose.add_argument(
        "--allow-many-to-many",
        action="store_true",
        help="Also use joins with no unique side, which multiply rows",
    )
    propose.add_argument("--no-designer", action="store_true", help="Only draw the outlines; ask no model")
    # Optional here: with a connection, each outline is tried against the database before it is kept.
    _connection_arguments(propose, required=False)

    run = commands.add_parser("run", help="Generate tasks from a graph store and validate each against the database.")
    _connection_arguments(run)
    run.add_argument("--store", required=True, type=Path, help="The database's graph store, built by `graph`")
    run.add_argument("--count", type=int, default=6, help="Tasks to propose (default 6)")
    run.add_argument("--seed", type=int, default=7)
    run.add_argument("--repairs", type=int, default=2, help="Times a refused task goes back to the author")
    run.add_argument("--max-joins", type=int, default=3)
    run.add_argument("--max-filters", type=int, default=3, help="Most filters in one outline (default 3)")
    run.add_argument("--out", type=Path, default=None, help="Folder for the run's output (default: runs/<time>)")

    validate = commands.add_parser("validate", help="Check a task package again, against the database as it is now.")
    validate.add_argument("package", type=Path, help="The package's folder")
    _connection_arguments(validate)
    validate.add_argument("--store", required=True, type=Path, help="The database's graph store, built by `graph`")
    validate.add_argument(
        "--without-solver",
        action="store_true",
        help="Run only the checks that need no model. Solver agreement is then reported as not run.",
    )

    export_ = commands.add_parser("export", help="Write task packages as benchmark-style records, in one zip archive.")
    export_.add_argument("packages", type=Path, help="A package, a folder of packages, or a run's folder")
    export_.add_argument("--out", required=True, type=Path, help="The archive to write; it must not exist")
    export_.add_argument("--format", choices=export_records.FORMATS, default=export_records.RECORDS)
    export_.add_argument("--without-sql", action="store_true", help="Leave the reference SQL out of every record")
    export_.add_argument("--without-results", action="store_true", help="Leave the expected results out")
    export_.add_argument(
        "--db-id", help="One name for the database in every record. By default, the name the packages record"
    )
    export_.add_argument(
        "--store", type=Path, help="The database's graph store; with it the export describes the tables"
    )

    evaluate_ = commands.add_parser(
        "evaluate", help="Score the built-in solvers on task packages: which return each task's expected result."
    )
    evaluate_.add_argument("packages", type=Path, help="A package, a folder of packages, or a run's folder")
    _connection_arguments(evaluate_)
    evaluate_.add_argument("--store", required=True, type=Path, help="The database's graph store, built by `graph`")
    evaluate_.add_argument(
        "--solver",
        action="append",
        choices=[k.value.replace(" ", "-") for k in SolverKind],
        help="A solver to score; repeat for several (default: all three)",
    )
    evaluate_.add_argument("--out", type=Path, default=None, help="Write the evaluation to this file as JSON")
    return parser


def _connection_arguments(parser: argparse.ArgumentParser, required: bool = True) -> None:
    parser.add_argument("--type", required=required, choices=[t.value for t in DatabaseType])
    parser.add_argument("--database", required=required, help="Database name; for sqlite, the path of the file")
    parser.add_argument("--host", default="")
    parser.add_argument("--port", type=int)
    parser.add_argument("--user", default="")
    parser.add_argument("--schema", default="", help="For postgresql: the schema to read (default: public)")
    parser.add_argument(
        "--plain",
        action="store_true",
        help="Do not encrypt the connection. Without this, a server that offers no encryption is refused",
    )


def _password(args: argparse.Namespace) -> str:
    if args.type == DatabaseType.SQLITE.value:
        return ""
    if PASSWORD_ENV in os.environ:
        return os.environ[PASSWORD_ENV]
    if sys.stdin.isatty():
        return getpass.getpass(f"Password for {args.user or 'the database account'}: ")
    return ""


def _print_schema(schema: SchemaInfo, counts: dict[str, int], show_columns: bool) -> None:
    tables = [t for t in schema.tables if not t.is_view]
    views = [t for t in schema.tables if t.is_view]
    print(f"{schema.database_type.value} database {schema.database}")
    print(
        f"{len(tables)} tables, {len(views)} views, {schema.column_count} columns, "
        f"{schema.tables_with_primary_key} with a primary key, "
        f"{schema.declared_foreign_key_count} declared foreign keys"
    )
    width = max((len(t.name) for t in schema.tables), default=5)
    print(f"\n{'TABLE'.ljust(width)}  {'COLUMNS':>7}  {'ROWS':>12}  KEYS")
    for t in schema.tables:
        if t.name in counts:
            rows = f"{counts[t.name]:,}"
        elif t.row_count is None:
            rows = "unknown"
        else:
            # "~" marks a database's estimate, so it is never read as a count.
            rows = f"{'' if t.row_count_exact else '~'}{t.row_count:,}"
        keys = []
        if t.primary_key:
            keys.append("pk(" + ", ".join(t.primary_key) + ")")
        keys += [f"fk({', '.join(fk.columns)} -> {fk.referenced_table})" for fk in t.foreign_keys]
        kind = " (view)" if t.is_view else ""
        print(f"{(t.name + kind).ljust(width)}  {len(t.columns):>7}  {rows:>12}  {' '.join(keys)}".rstrip())
        if show_columns:
            for c in t.columns:
                null = "" if c.nullable else " not null"
                print(f"    {c.name}  {c.data_type.value}  [{c.native_type}]{null}")


def _settings(args: argparse.Namespace) -> ConnectionSettings:
    return ConnectionSettings(
        type=DatabaseType(args.type),
        database=args.database,
        host=args.host,
        schema_name=args.schema,
        port=args.port,
        user=args.user,
        password=_password(args),
        encrypted=not args.plain,
    )


def _show_progress() -> Callable[[BuildProgress], None] | None:
    """A function that keeps one line of the terminal saying where a build is, or None when nobody is watching.

    Written to standard error and only to a terminal, so that the report on
    standard output is the same whether or not it is piped somewhere.
    """
    if not sys.stderr.isatty():
        return None

    def show(progress: BuildProgress) -> None:
        steps = f" {progress.done:,} of {progress.total:,}" if progress.total else ""
        # \r returns to the start of the line and \033[K clears what the last, longer, line left.
        print(f"\r\033[K{progress.stage}{steps}", end="\n" if progress.stage == FINISHING else "", file=sys.stderr)
        sys.stderr.flush()

    return show


def _graph(args: argparse.Namespace) -> int:
    scope = tuple(t.strip() for t in args.tables.split(",") if t.strip()) if args.tables else None
    options = BuildOptions(scope=scope, detect_personal_data=not args.no_personal_data_detection)
    with connect(_settings(args)) as connector:
        report = build_graph(connector, args.store, args.id or args.database, options, _show_progress())
    # Opened again read-only, so what is printed is what a reader will find.
    started = time.monotonic()
    with GraphStore.open(report.path) as store:
        counts, source = store.counts(), store.source()
    open_seconds = time.monotonic() - started

    print(f"Graph of {source['database_type']} database {source['database']} at {report.path}")
    print(f"Snapshot {source['snapshot']}")
    print(f"{counts.tables} tables and views, {counts.columns} columns, {counts.declared_joins} declared joins")
    print(
        f"{counts.values:,} distinct values indexed from {counts.indexed_columns} columns "
        f"({counts.value_edges:,} column values in all)"
    )
    print("\nColumn roles:")
    for role, n in report.roles.items():
        print(f"  {n:>6}  {role}")
    if report.not_indexed:
        print("\nColumns not indexed, and why:")
        for reason, n in report.not_indexed.items():
            print(f"  {n:>6}  {reason}")
    off = " (detection was switched off)" if args.no_personal_data_detection else ""
    print(f"\nMarked as personal data: {report.personal_by_name} by name, {report.personal_by_values} by values{off}")
    if report.join_pairs:
        by = ", ".join(f"{n} by {evidence}" for evidence, n in report.joins_by_evidence.items()) or "none"
        print(
            f"\nJoins inferred: {report.joins_inferred} ({by}) from {report.join_pairs:,} pairs of columns, "
            f"{report.join_pairs_asked_of_source:,} of them measured in the source."
        )
        print(f"{report.joins_trusted} are strong enough to make tasks from.")
        for reason, n in report.join_pairs_not_measured.items():
            print(f"{n} pairs were not measured: {reason}.")
        if report.noise_names:
            print(f"Column names shared by too many tables to say which join: {', '.join(report.noise_names)}")
        rejected = f", {report.descriptions_rejected} rejected by a person" if report.descriptions_rejected else ""
        print(f"Code columns linked to what their codes mean: {report.codes_described}{rejected}.")
        for why in report.descriptions_not_read:
            print(f"  not read: {why}")
    if report.columns_truncated:
        print(f"{report.columns_truncated} indexed columns have more distinct values than the cap per column.")
    if report.tables_sampled:
        print(f"Read from a sample: {', '.join(report.tables_sampled)}")
    if report.tables_without_checksum:
        print(f"{len(report.tables_without_checksum)} tables have no checksum and are tracked by row count.")
    for cap in report.caps_reached:
        print(f"Reached {cap}.")
    print(
        f"\n{report.queries:,} queries to the source. Reading it took {report.read_seconds:.1f} s, "
        f"inferring joins {report.join_seconds:.1f} s, writing the store {report.write_seconds:.1f} s; "
        f"opened and counted in {open_seconds:.2f} s; "
        f"{report.disk_bytes:,} bytes on disk."
    )
    if report.replaced:
        print("Replaced the store that was there.")
    return EXIT_OK


def _find(args: argparse.Namespace) -> int:
    with GraphStore.open(args.store) as store:
        homes = store.find_value(args.value)
    if not homes:
        print(f"No indexed column holds {args.value!r}.")
        return EXIT_OK
    print(f"{args.value!r} is stored in {len(homes)} column{'s' if len(homes) != 1 else ''}:")
    width = max(len(f"{h.table}.{h.column}") for h in homes)
    for h in homes:
        print(f"  {(h.table + '.' + h.column).ljust(width)}  {h.rows:>8,} rows  {h.role:<9}  as {h.stored!r}")
    return EXIT_OK


def _joins(args: argparse.Namespace) -> int:
    with GraphStore.open(args.store) as store:
        joins = store.joins(args.table, args.min)
    if not joins:
        print("No joins.")
        return EXIT_OK
    print(f"{len(joins)} join{'s' if len(joins) != 1 else ''}:")
    for j in joins:
        pair = f"{j['from_table']}.{j['from_column']} = {j['to_table']}.{j['to_column']}"
        if j["origin"] == "declared":
            print(f"  declared  {pair}")
            continue
        part = " (of a sample)" if j["partial"] else ""
        print(
            f"  {j['confidence']:.2f}  {pair}\n"
            f"        by {j['evidence']}, {j['cardinality'].replace('_', ' ')}; "
            f"{j['overlap_from']:.0%} of the first side's values are in the second, "
            f"{j['overlap_to']:.0%} the other way; measured in the {j['measured']}{part}"
        )
    return EXIT_OK


def _test(args: argparse.Namespace) -> int:
    settings = _settings(args)
    found = check_connection(settings)
    if args.json:
        # Without the list of tables: `schema` prints that, and a check's answer stays short.
        print(json.dumps(found.model_dump(mode="json", exclude={"listed"}), indent=2))
        return EXIT_OK if found.ok else EXIT_FAILED

    def known(value: bool | None) -> str:
        return "not known" if value is None else "yes" if value else "no"

    where = f" at {settings.host}:{settings.port}" if settings.host and settings.port else ""
    print(f"{settings.type.value} database {settings.database}{where}")
    print(f"{'ok' if found.ok else 'FAILED':<10} {found.detail}")
    if found.server_version is not None:
        print(f"{'server':<10} {found.server_version}")
        # Shown as not known for a file: there is no connection to encrypt.
        print(f"{'encrypted':<10} {known(found.encrypted)}")
    if found.write_access is not None:
        print(f"{'can write':<10} {known(found.write_access.can_write)}. {found.write_access.reason}.")
        if found.write_access.can_write:
            print(f"{'':<10} Only reads are sent; an account that can only read is the stronger guarantee.")
    if found.outcome is Outcome.NOT_ENCRYPTED:
        print(f"{'':<10} For a database on this machine, --plain connects without encryption.")
    print(f"{'took':<10} {found.seconds:.1f} s, {found.queries} queries")
    return EXIT_OK if found.ok else EXIT_FAILED


def _schema(args: argparse.Namespace) -> int:
    settings = _settings(args)
    with connect(settings) as connector:
        schema = connector.read_schema()
        counts = {t.name: connector.count_rows(t.name) for t in schema.tables} if args.exact_counts else {}
    if args.json:
        data = schema.model_dump(mode="json")
        if counts:
            for table in data["tables"]:
                table["row_count"], table["row_count_exact"] = counts[table["name"]], True
        print(json.dumps(data, indent=2))
    else:
        _print_schema(schema, counts, args.columns)
    return EXIT_OK


def _print_outline(number: int, outline: Outline) -> None:
    f = outline.facets
    hard = [f"{f.joins} join{'s' if f.joins != 1 else ''}"]
    if f.value_ambiguity > 1:
        hard.append(f"a value held by {f.value_ambiguity} columns")
    if f.code_spelling:
        hard.append("a value stored as a code")
    if f.filters > 1:
        hard.append(f"{f.filters} filters")
    if f.lists_or_exclusions:
        n = f.lists_or_exclusions
        hard.append("1 list or exclusion" if n == 1 else f"{n} lists or exclusions")
    if f.second_measure:
        hard.append("two figures per group")
    if f.keeps_groups:
        hard.append("groups kept by their count")
    if f.lookup:
        hard.append("a code read through its lookup")
    print(f"{number:>3}. [{outline.shape.value}, {f.difficulty}: {', '.join(hard)}]")
    print(f"     {outline.describe()}")


def _propose(args: argparse.Namespace) -> int:
    try:
        shapes = tuple(Shape(s.strip()) for s in args.shapes.split(",") if s.strip()) or tuple(Shape)
    except ValueError as e:
        print(f"error: {e}. Shapes are: {', '.join(s.value for s in Shape)}", file=sys.stderr)
        return EXIT_USAGE
    options = OutlineOptions(
        count=args.count,
        shapes=shapes,
        seed=args.seed,
        max_joins=args.max_joins,
        max_filters=args.max_filters,
        allow_many_to_many=args.allow_many_to_many,
    )
    if bool(args.type) != bool(args.database):
        print("error: to try outlines against a database, give both --type and --database", file=sys.stderr)
        return EXIT_USAGE
    dropped: list[tuple[Outline, str]] = []
    with contextlib.ExitStack() as opened:
        store = opened.enter_context(GraphStore.open(args.store))
        trying = None
        if args.type:
            connector = opened.enter_context(connect(_settings(args)))
            trying = Trying(connector, scope_from_store(store, options.trust_joins_from))
        if args.no_designer and trying is None:
            drawn = draw_outlines(store, options)
            for i, outline in enumerate(drawn.outlines, 1):
                _print_outline(i, outline)
            proposals, refused, failed, stopped, who = len(drawn.outlines), [], [], "", ""
        elif args.no_designer:
            wider = replace(options, count=options.count * TRIED_OVERDRAW, floors_beside_filters=True)
            drawn, kept = draw_outlines(store, wider), 0
            for outline in drawn.outlines:
                if kept == options.count:
                    break
                tried = try_outline(outline, trying)
                if tried.outline is None:
                    dropped.append((outline, tried.reason))
                    continue
                kept += 1
                _print_outline(kept, tried.outline)
            proposals, refused, failed, stopped, who = kept, [], [], "", ""
        else:
            load_dotenv(Path.cwd() / ".env", override=False)
            settings = ModelSettings.from_env(os.environ)
            designer = client_for(settings.for_role(Role.DESIGNER), settings)
            result = propose(store, designer, options, trying=trying)
            drawn, refused, failed, stopped = result.drawn, result.refused, result.failed, result.stopped
            dropped = result.dropped
            proposals, who = len(result.proposals), f" Designer: {result.provider} {result.model}."
            for i, p in enumerate(result.proposals, 1):
                _print_outline(i, p.outline)
                print(f"     {p.title}: {p.intent}")
            for outline, reason in refused:
                print(f"  refused by the designer: {reason}\n     {outline.describe()}")
            for outline, error in failed:
                print(f"  no answer from the designer: {error}\n     {outline.describe()}")
    print(
        f"\n{proposals} of {args.count} wanted. Outlines drawn: {len(drawn.outlines)}; duplicates dropped: "
        f"{drawn.duplicates}; refused: {len(refused)}; no answer: {len(failed)}.{who}"
    )
    print(f"Tables used: {drawn.tables_used} of {drawn.tables_available} that could start an outline.")
    for reason, n in drawn.dead_ends.items():
        print(f"{n} attempts ended early: {reason}.")
    if args.type:
        print(f"Each outline was tried against the database first; {len(dropped)} dropped:")
        for outline, reason in dropped:
            print(f"  {reason}\n     {outline.describe()}")
    else:
        print("The outlines were not tried against the database. Give a connection (--type, --database) to try them.")
    if stopped:
        print(f"Stopped early: {stopped}", file=sys.stderr)
        return EXIT_FAILED
    return EXIT_OK


def _ground(args: argparse.Namespace) -> int:
    with GraphStore.open(args.store) as store:
        grounding = ground(store, args.question)
    print(describe(grounding))
    if grounding.tables:
        print("Tables suggested, best first:")
        for name, score, why in grounding.tables:
            print(f"  {name}  {score:.2f}  {why}")
    else:
        print("No table was found for the question.")
    return EXIT_OK


def _export(args: argparse.Namespace) -> int:
    folders = package_folders(args.packages)
    if args.out.exists():
        print(f"error: {args.out} already exists", file=sys.stderr)
        return EXIT_USAGE
    packages = [task_package.read(folder) for folder in folders]
    try:
        named = args.db_id or export_records.db_id_from(str(packages[0].provenance.get("database") or ""))
        choices = export_records.Choices(args.format, not args.without_sql, not args.without_results, named)
    except export_records.ExportError as e:
        print(f"error: {e}", file=sys.stderr)
        return EXIT_USAGE
    items = [export_records.Item(package, package.id) for package in packages]
    schema = None
    if args.store is not None:
        tables = [t.name for package in packages for t in package.tables]
        with GraphStore.open(args.store) as store:
            schema = schema_of(store, tables)
    source = {
        "kind": "packages",
        "from": args.packages.name,
        "runs": sorted({str(p.provenance.get("run", "")) for p in packages} - {""}),
    }
    made_at = datetime.now(UTC).isoformat(timespec="seconds")
    held = export_records.files(items, choices, source, made_at, schema)
    args.out.write_bytes(export_records.archive(held))
    left_out = f" Left out: {' and '.join(choices.left_out)}." if choices.left_out else ""
    tasks = f"{len(items)} task{'s' if len(items) != 1 else ''}"
    print(f"Wrote {tasks} to {args.out} in the {choices.format} format.{left_out}")
    if schema is None:
        print("No graph store was given, so the export does not describe the tables.")
    return EXIT_OK


def _evaluate(args: argparse.Namespace) -> int:
    cases = cases_from_packages(args.packages)
    kinds = [SolverKind(k.replace("-", " ")) for k in args.solver] if args.solver else list(SolverKind)
    load_dotenv(Path.cwd() / ".env", override=False)
    settings = ModelSettings.from_env(os.environ)
    solver = client_for(settings.for_role(Role.SOLVER), settings)
    with GraphStore.open(args.store) as store, connect(_settings(args)) as connector:
        outcome = evaluate(cases, store, connector, solver, kinds)
    data = outcome.as_data()
    print(f"{len(cases)} task{'s' if len(cases) != 1 else ''}; solver model {solver.provider} {solver.model}.")
    print("A solver is given only the question, and finds its own tables. Solved means its SQL returned")
    print("the task's expected result.")
    for kind in kinds:
        known = [a for a in outcome.attempts if a.solver == kind.value and a.covered is not None]
        shown = f"; shown the reference's tables for {sum(a.covered for a in known)} of {len(known)}" if known else ""
        print(f"  {kind.value:<19} solved {outcome.solved_by(kind)} of {len(cases)}{shown}")
    for case in cases:
        print(f"{case.id}  {case.question[:100]}")
        for a in outcome.attempts:
            if a.case == case.id:
                print(f"    {a.solver:<19} {'solved' if a.solved else 'not solved'}: {a.outcome[:110]}")
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(data, indent=2, default=str) + "\n")
        print(f"Written to {args.out}")
    return EXIT_OK


def _validate(args: argparse.Namespace) -> int:
    solver = None
    if not args.without_solver:
        load_dotenv(Path.cwd() / ".env", override=False)
        settings = ModelSettings.from_env(os.environ)
        solver = client_for(settings.for_role(Role.SOLVER), settings)
    with GraphStore.open(args.store) as store, connect(_settings(args)) as connector:
        outcome = revalidate(args.package, store, connector, solver)
    package = outcome.package
    print(f"{package.id}  {package.title}")
    print(f"Q: {package.question}")
    if outcome.changed:
        print("Stale: the data has changed since this task was validated.")
        for table, what in outcome.changed.items():
            print(f"  {table}: {what}")
    else:
        print(f"The {len(package.tables)} tables it reads are as they were at snapshot {package.snapshot}.")
    for check in outcome.checks:
        print(f"  {'pass' if check.passed else 'FAIL'}  {check.name}: {check.detail}")
    if not outcome.solver_agreement_run:
        print("  not run  solvers_agree: no solver was used, so the question was not tested again.")
    if outcome.reproduced is True:
        print(f"The reference SQL returned the expected result again ({len(package.rows)} rows).")
    elif outcome.reproduced is False:
        print("The reference SQL no longer returns the expected result.")
    else:
        print("The reference SQL was not run.")
    print("Valid." if outcome.ok else "Not valid as it stands.")
    return EXIT_OK if outcome.ok else EXIT_FAILED


def _run(args: argparse.Namespace) -> int:
    load_dotenv(Path.cwd() / ".env", override=False)
    settings = ModelSettings.from_env(os.environ)
    designer = client_for(settings.for_role(Role.DESIGNER), settings)
    author = client_for(settings.for_role(Role.AUTHOR), settings)
    solver = client_for(settings.for_role(Role.SOLVER), settings)
    describer = client_for(settings.for_role(Role.DESCRIBER), settings)
    options = pipeline.RunOptions(
        outlines=OutlineOptions(
            count=args.count, seed=args.seed, max_joins=args.max_joins, max_filters=args.max_filters
        ),
        repairs=args.repairs,
    )
    with GraphStore.open(args.store) as store, connect(_settings(args)) as connector:
        source = store.source()
        if source["database"] != args.database:
            # A store built from another database would validate tasks against the wrong data.
            print(
                f"error: the store at {args.store} was built from {source['database']!r}, not {args.database!r}",
                file=sys.stderr,
            )
            return EXIT_FAILED
        result = pipeline.run(store, connector, designer, author, solver, describer, options)
        run_id = package_stage.new_run_id()
        out = args.out or Path("runs") / run_id
        info = package_stage.RunInfo(run_id=run_id, source=source, seed=args.seed, wanted=args.count)
        written = package_stage.write_run(out, result, info, store)

    for number, t in enumerate(result.tasks, 1):
        draft = t.draft
        state = t.status if t.status != "rejected by the checks" else f"rejected by the checks: {t.failed_check}"
        o = t.proposal.outline
        print(f"{number:>3}. {t.proposal.title}  [{o.shape.value}, {o.facets.difficulty}]  {state}")
        if draft is not None:
            print(f"     Q: {draft.question}")
        if not t.accepted and t.attempts:
            last = t.attempts[-1]
            print(f"     {last.checks[-1].detail if last.checks else last.error}")
        for note in t.advisory:
            if note.name == "in_words":
                print(f"     In words: {note.detail}")
            elif not note.passed:
                print(f"     Note: {note.detail}")
        print(f"     attempts: {len(t.attempts)}" + (f"; {len(t.result.rows)} rows" if t.result else ""))
    reasons: dict[str, int] = {}
    for t in result.with_status("rejected by the checks"):
        reasons[t.failed_check] = reasons.get(t.failed_check, 0) + 1
    print(
        f"\n{len(result.accepted)} accepted, {len(result.with_status('ambiguous'))} ambiguous, "
        f"{len(result.with_status('unsolved'))} unsolved, {len(result.with_status('rejected by the checks'))} "
        f"rejected by the checks, {len(result.with_status('not written'))} not written, "
        f"of {len(result.proposed.proposals)} proposed "
        f"({len(result.proposed.refused)} refused by the designer)."
    )
    for reason, n in sorted(reasons.items(), key=lambda item: -item[1]):
        print(f"  {n} rejected at {reason}")
    print(
        f"Designer {result.proposed.provider} {result.proposed.model}; author {result.author_provider} "
        f"{result.author_model}; solver {result.solver_provider} {result.solver_model}, shown {result.solver_kind}."
    )
    print(f"{result.seconds:.0f} s, {result.queries} queries to the source.")
    if result.accepted and (result.author_provider, result.author_model) == (
        result.solver_provider,
        result.solver_model,
    ):
        print("The solver is the same model as the author, so it may share the author's mistakes.")
    print("Accepted tasks have solver agreement, which is evidence and not proof. They still need a person's review.")
    packages = [t["package"] for t in written["tasks"] if t["package"]]
    print(
        f"Written to {out}: report.md, report.json and {len(packages)} task package{'s' if len(packages) != 1 else ''}."
    )
    if result.stopped:
        print(f"Stopped early: {result.stopped}", file=sys.stderr)
        return EXIT_FAILED
    return EXIT_OK


def _models() -> int:
    # Only the folder the command is run in, and never over a variable that is
    # already set: what the shell says wins over the file.
    load_dotenv(Path.cwd() / ".env", override=False)
    settings = ModelSettings.from_env(os.environ)
    results = check_roles(settings)
    width = max((len(r.model) for r in results), default=0)
    for r in results:
        where = "stays on this machine" if r.provider == "ollama" else "sent to the gateway"
        state = "ok    " if r.ok else "FAILED"
        took = f"{r.seconds:.1f} s" if r.seconds else "same model as above"
        line = f"{r.role.value:<9}  {state}  {r.provider:<7}  {r.model.ljust(width)}"
        print(f"{line}  {where}; {r.detail}; {took}")
    return EXIT_OK if all(r.ok for r in results) else EXIT_FAILED


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "schema":
            return _schema(args)
        if args.command == "test":
            return _test(args)
        if args.command == "graph":
            return _graph(args)
        if args.command == "find":
            return _find(args)
        if args.command == "joins":
            return _joins(args)
        if args.command == "models":
            return _models()
        if args.command == "propose":
            return _propose(args)
        if args.command == "run":
            return _run(args)
        if args.command == "validate":
            return _validate(args)
        if args.command == "ground":
            return _ground(args)
        if args.command == "evaluate":
            return _evaluate(args)
        if args.command == "export":
            return _export(args)
    except PackageError as e:
        print(f"error: {e}", file=sys.stderr)
        return EXIT_FAILED
    except EngineError as e:
        # The engine's own errors are written for people and hold no secret.
        print(f"error: {e}", file=sys.stderr)
        if isinstance(e, ConnectorError) and e.kind is Failure.NOT_ENCRYPTED:
            print("For a database on this machine, --plain connects without encryption.", file=sys.stderr)
        return EXIT_FAILED
    return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
