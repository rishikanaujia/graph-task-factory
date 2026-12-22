"""A run end to end: propose, write, check, repair, accept or reject. Models are scripted."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from graph_task_factory.engine import cli, pipeline
from graph_task_factory.engine.advisory import Described
from graph_task_factory.engine.checks import HARD_CHECKS
from graph_task_factory.engine.connectors import connect
from graph_task_factory.engine.errors import LLMError, RunStopped
from graph_task_factory.engine.graph import BuildOptions, GraphStore, build_graph
from graph_task_factory.engine.graph.decisions import Decisions
from graph_task_factory.engine.llm import KeyedLLM, ScriptedLLM
from graph_task_factory.engine.models import ConnectionSettings, DatabaseType
from graph_task_factory.engine.solvers import Solved, SolverKind, schema_text, tables_to_show
from graph_task_factory.engine.stages.author import AUTHOR_SYSTEM, Written, author_prompt, table_context
from graph_task_factory.engine.stages.outline import (
    FilterKind,
    Outline,
    OutlineFilter,
    OutlineOptions,
    Shape,
    draw_outlines,
)
from graph_task_factory.engine.stages.propose import TRIED_OVERDRAW, Intent, Proposal, propose
from graph_task_factory.engine.stages.trial import Trying, try_outline
from graph_task_factory.engine.stages.validate import scope_from_store
from graph_task_factory.utils import task_package


def intent(title: str = "A task") -> Intent:
    return Intent(title=title, intent="What a person would want to know.", would_anyone_ask=True)


def sql_for(outline: Outline) -> str:
    """Correct SQLite for an outline, written the way a careful author would."""
    select = ", ".join(f"{t}.{c}" for t, c in outline.returns.columns)
    joins = " ".join(
        f"JOIN {j.to_table} ON {j.from_table}.{j.from_column} = {j.to_table}.{j.to_column}" for j in outline.joins
    )
    where = " AND ".join(condition_for(f) for f in outline.filters)
    tail = f" WHERE {where}" if where else ""
    r = outline.returns
    if outline.shape in (Shape.FILTER, Shape.JOIN):
        return f"SELECT DISTINCT {select} FROM {outline.root} {joins}{tail}"
    total = figure_for(r.function, r.measure)
    also = f", {figure_for(r.second.function, r.second.measure)} AS also" if r.second else ""
    having = f" HAVING COUNT(*) >= {r.at_least}" if r.at_least is not None else ""
    text = f"SELECT {select}, {total} AS total{also} FROM {outline.root} {joins}{tail} GROUP BY {select}{having}"
    return f"{text} ORDER BY total DESC, {select} LIMIT {r.limit}" if r.limit else text


def figure_for(function: str | None, measure: tuple[str, str] | None) -> str:
    return "COUNT(*)" if function == "count" or measure is None else f"{function.upper()}({measure[0]}.{measure[1]})"


def condition_for(f: OutlineFilter) -> str:
    """A filter as SQL, of its kind (docs/product/R17.md)."""
    where = f"{f.table}.{f.column}"
    if f.kind is FilterKind.ONE_OF:
        return f"{where} IN ({', '.join(repr(v) for v in f.compared)})"
    return f"{where} <> '{f.value}'" if f.kind is FilterKind.NOT else f"{where} = '{f.value}'"


def question_for(outline: Outline) -> str:
    """A question that is unlike any other outline's, so a stand-in solver can tell which task it is asked about."""
    return f"What does the data say about task {outline.signature}?"


def written(outline: Outline, question: str | None = None) -> Written:
    return Written(question=question or question_for(outline), sql=sql_for(outline))


def solver_for(outlines: list[Outline]) -> KeyedLLM:
    """A solver that, asked about a task, writes that task's correct SQL; asked anything else, finds nothing."""
    answers = {o.signature: Solved(sql=sql_for(o)) for o in outlines}
    return KeyedLLM(answers, default=Solved(sql="SELECT 'no idea' AS answer"), model="solver-model")


# These tests are about the steps of a run, not about drawing: one filter per outline, so that a draft written to
# its outline passes. With more, two filters can keep the same rows and check 6 rightly refuses the task
# (docs/product/R17.md); that is tested in test_checks.py.
def tried_outlines(sales_paths: tuple[Path, Path], count: int, **options: object) -> list[Outline]:
    """The outlines a run of `count` with the default seed proposes, in order, before the designer: drawn as
    proposing draws them, and kept, with their floors set, by the trial against the database. A run of fewer
    draws the start of the same outlines."""
    db, store_path = sales_paths
    with (
        GraphStore.open(store_path) as store,
        connect(ConnectionSettings(type=DatabaseType.SQLITE, database=str(db))) as connector,
    ):
        drawing = OutlineOptions(max_filters=1, count=count * TRIED_OVERDRAW, floors_beside_filters=True, **options)  # type: ignore[arg-type]
        trying = Trying(connector, scope_from_store(store))
        tried = [try_outline(o, trying).outline for o in draw_outlines(store, drawing).outlines]
    return [o for o in tried if o is not None]


@pytest.fixture
def outlines(sales_paths: tuple[Path, Path]) -> list[Outline]:
    """The outlines a run with the default seed will propose, in order."""
    return tried_outlines(sales_paths, 8)


def run(  # noqa: ANN201
    sales_paths: tuple[Path, Path],
    designer: ScriptedLLM,
    author: ScriptedLLM,
    count: int,
    solver: KeyedLLM | None = None,
    describer: ScriptedLLM | None = None,
    **options: object,
):
    db, store_path = sales_paths
    with (
        GraphStore.open(store_path) as store,
        connect(ConnectionSettings(type=DatabaseType.SQLITE, database=str(db))) as connector,
    ):
        solver = solver or solver_for(tried_outlines(sales_paths, 16))
        return pipeline.run(
            store,
            connector,
            designer,
            author,
            solver,
            describer,
            pipeline.RunOptions(outlines=OutlineOptions(max_filters=1, count=count), **options),  # type: ignore[arg-type]
        )


def test_tasks_written_correctly_are_accepted_first_time(
    sales_paths: tuple[Path, Path], outlines: list[Outline]
) -> None:
    """Three proposals, three correct drafts: three tasks accepted, each with every check passed and its result kept."""
    designer = ScriptedLLM([intent(f"Task {i}") for i in range(3)])
    author = ScriptedLLM([written(o) for o in outlines[:3]], provider="scripted", model="author-model")
    result = run(sales_paths, designer, author, count=3)
    assert len(result.accepted) == 3 and not result.rejected and not result.stopped
    for task in result.tasks:
        (attempt,) = task.attempts
        assert [c.name for c in attempt.checks] == [name for name, _ in HARD_CHECKS]
        assert all(c.passed for c in attempt.checks)
        assert task.result is not None and task.result.rows and task.failed_check == ""
    assert (result.author_provider, result.author_model) == ("scripted", "author-model")
    assert result.queries > 0 and author.remaining == 0


def test_a_refused_draft_goes_back_to_the_author_with_the_reason(
    sales_paths: tuple[Path, Path], outlines: list[Outline]
) -> None:
    """The first draft writes to the database: it is refused, the author is told why, and the second is accepted."""
    bad = Written(question="What is there?", sql="DELETE FROM orders")
    author = ScriptedLLM([bad, written(outlines[0])])
    result = run(sales_paths, ScriptedLLM([intent()]), author, count=1)
    (task,) = result.tasks
    assert task.accepted and len(task.attempts) == 2
    assert task.attempts[0].checks[-1].name == "sql_is_one_read_only_query" and not task.attempts[0].checks[-1].passed
    second = author.calls[1].prompt
    assert "Attempt 1 was refused." in second and "DELETE FROM orders" in second
    assert "not a single read-only query" in second and "Write the task again" in second
    assert "Attempt 1" not in author.calls[0].prompt


def test_a_task_is_rejected_when_its_repairs_run_out(sales_paths: tuple[Path, Path], outlines: list[Outline]) -> None:
    """With one repair allowed, two bad drafts reject the task; the next task is still written."""
    bad = Written(question="Which rows where region_cd is set?", sql=sql_for(outlines[0]))
    author = ScriptedLLM([bad, bad, written(outlines[1])])
    result = run(sales_paths, ScriptedLLM([intent("One"), intent("Two")]), author, count=2, repairs=1)
    first, second = result.tasks
    assert not first.accepted and len(first.attempts) == 2 and first.failed_check == "question_has_no_solution"
    assert first.result is None and second.accepted
    assert [t.proposal.title for t in result.rejected] == ["One"]


def test_an_author_with_no_usable_answer_rejects_that_task_and_the_run_goes_on(
    sales_paths: tuple[Path, Path], outlines: list[Outline]
) -> None:
    """One failed call rejects one task with the error recorded; it is not retried, and the next task proceeds."""
    author = ScriptedLLM([LLMError("no answer that fits Written"), written(outlines[1])])
    result = run(sales_paths, ScriptedLLM([intent("One"), intent("Two")]), author, count=2)
    first, second = result.tasks
    assert not first.accepted and first.attempts[0].draft is None and "no answer that fits" in first.attempts[0].error
    assert first.failed_check == "the author gave no usable answer"
    # Nothing was checked, so no check rejected it: it is its own outcome.
    assert first.status == "not written" and result.with_status("rejected by the checks") == []
    assert second.accepted and not result.stopped


def test_an_author_that_keeps_failing_stops_the_run(sales_paths: tuple[Path, Path]) -> None:
    """Three failures in a row: the run stops and says why, without asking about every remaining task."""
    author = ScriptedLLM([LLMError("The model gateway refused the key")] * 10)
    result = run(sales_paths, ScriptedLLM([intent()] * 5), author, count=5)
    assert len(author.calls) == 3 and len(result.tasks) == 3 and not result.accepted
    assert "the author failed 3 times in a row" in result.stopped and "refused the key" in result.stopped


def test_a_designer_that_cannot_be_used_stops_the_run_before_any_task(sales_paths: tuple[Path, Path]) -> None:
    """No proposals, no author calls, and the reason is reported."""
    author = ScriptedLLM([])
    result = run(sales_paths, ScriptedLLM([LLMError("Ollama could not be reached")] * 5), author, count=3)
    assert result.tasks == [] and author.calls == [] and "designer failed" in result.stopped


def test_the_author_is_told_the_tables_their_stored_values_and_never_personal_values(
    sales_paths: tuple[Path, Path], outlines: list[Outline]
) -> None:
    """The context lists each outline table's columns and category values; email is named for joining only."""
    with GraphStore.open(sales_paths[1]) as store:
        outline = next(o for o in outlines if "customers" in o.tables)
        context = table_context(store, outline)
    assert "Table customers:" in context and "'ENT'" in context and "'GOV'" in context
    assert "email TEXT (personal data: join on it only)" in context
    assert "@example.com" not in context
    proposal = Proposal(outline=outline, title="T", intent="What someone wants.")
    prompt = author_prompt(proposal, context, [])
    assert prompt.startswith("What the person wants to know: What someone wants.") and outline.describe() in prompt
    assert "{dialect}" in AUTHOR_SYSTEM and "SQLite" in AUTHOR_SYSTEM.format(dialect="SQLite")


# ---------------------------------------------------------------- the run command


def test_the_run_command_writes_every_task_attempt_and_check(
    sales_paths: tuple[Path, Path],
    outlines: list[Outline],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """One task accepted and one rejected: a package for the first, and a report that holds both with their reasons."""
    db, store = sales_paths
    monkeypatch.chdir(tmp_path)
    designer = ScriptedLLM([intent("Kept"), intent("Dropped")], model="designer-model")
    refused = Written(question="What is in region_cd?", sql=sql_for(outlines[1]))
    author = ScriptedLLM([written(outlines[0]), refused, refused, refused], model="author-model")
    clients = iter([designer, author, solver_for(outlines), None])
    monkeypatch.setattr(cli, "client_for", lambda chosen, settings: next(clients))
    out = tmp_path / "out"
    code = cli.main(
        [
            "run",
            "--type",
            "sqlite",
            "--database",
            str(db),
            "--store",
            str(store),
            "--count",
            "2",
            "--max-filters",
            "1",
            "--out",
            str(out),
        ]
    )
    assert code == cli.EXIT_OK
    printed = capsys.readouterr().out
    assert "1 accepted, 0 ambiguous, 0 unsolved, 1 rejected by the checks, 0 not written, of 2 proposed" in printed
    assert "1 rejected at question_has_no_solution" in printed
    assert "solver scripted solver-model, shown schema with values" in printed
    assert "evidence and not proof" in printed

    assert "report.md, report.json and 1 task package" in printed

    record = json.loads((out / "report.json").read_text())
    assert (record["accepted"], record["rejected_by_the_checks"], record["wanted"]) == (1, 1, 2)
    assert (record["ambiguous"], record["unsolved"]) == (0, 0)
    assert record["author"] == {"provider": "scripted", "model": "author-model"}
    assert "not proof" in record["note"] and record["rejected_at"] == {"question_has_no_solution": 1}
    assert record["solver"] == {"provider": "scripted", "model": "solver-model", "shown": "schema with values"}
    kept, dropped = record["tasks"]
    assert kept["status"] == "accepted" and kept["package"] == "tasks/001-kept" and len(kept["attempts"]) == 1
    assert dropped["status"] == "rejected by the checks" and dropped["package"] is None
    assert len(dropped["attempts"]) == 3 and dropped["failed_check"] == "question_has_no_solution"
    assert all(a["refused_by"] == "question_has_no_solution" for a in dropped["attempts"])

    # Only the accepted task became a package, and it reads back as a sound one.
    assert [p.name for p in (out / "tasks").iterdir()] == ["001-kept"]
    package = task_package.read(out / "tasks" / "001-kept")
    assert (
        package.sql == sql_for(outlines[0]) and package.rows and package.outline["signature"] == outlines[0].signature
    )
    assert [c.name for c in package.checks] == [name for name, _ in HARD_CHECKS]
    markdown = (out / "report.md").read_text()
    assert (
        "### 1. Kept (accepted) → `tasks/001-kept`" in markdown
        and "### 2. Dropped (rejected by the checks)" in markdown
    )


def test_the_run_command_refuses_a_store_built_from_another_database(
    sales_paths: tuple[Path, Path],
    people_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Tasks must be validated against the database their graph was built from."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "client_for", lambda chosen, settings: ScriptedLLM([]))
    code = cli.main(["run", "--type", "sqlite", "--database", str(people_path), "--store", str(sales_paths[1])])
    assert code == cli.EXIT_FAILED
    assert "was built from" in capsys.readouterr().err
    assert not (tmp_path / "runs").exists()


# ---------------------------------------------------------------- solver agreement in a run


def test_a_task_the_solvers_read_another_way_is_ambiguous_and_is_not_sent_back_for_repair(
    sales_paths: tuple[Path, Path], outlines: list[Outline]
) -> None:
    """Every check but the last passes; the solvers agree on another result. Rejected, with the author asked once."""
    author = ScriptedLLM([written(outlines[0])])
    rival = Solved(sql="SELECT kind, COUNT(*) AS n FROM lonely GROUP BY kind")
    result = run(sales_paths, ScriptedLLM([intent()]), author, count=1, solver=KeyedLLM({}, default=rival))
    (task,) = result.tasks
    assert not task.accepted and task.status == "ambiguous" and len(task.attempts) == 1
    assert len(author.calls) == 1
    assert task.failed_check == "solvers_agree" and task.result is None
    assert [t.status for t in result.with_status("ambiguous")] == ["ambiguous"] and not result.accepted


def test_a_task_no_solver_reaches_is_unsolved(sales_paths: tuple[Path, Path], outlines: list[Outline]) -> None:
    """The solver cannot write SQL that runs: the task is unsolved, kept apart from tasks the checks rejected."""
    solver = KeyedLLM({}, default=Solved(sql="SELECT nothing_here FROM nowhere"))
    result = run(sales_paths, ScriptedLLM([intent()]), ScriptedLLM([written(outlines[0])]), count=1, solver=solver)
    assert [t.status for t in result.tasks] == ["unsolved"]
    assert result.with_status("rejected by the checks") == []
    assert (result.solver_provider, result.solver_kind) == ("scripted", "schema with values")


def test_an_accepted_task_carries_advisory_checks_that_decide_nothing(
    sales_paths: tuple[Path, Path], outlines: list[Outline]
) -> None:
    """The describer's words and the triviality check are recorded; a describer that fails changes nothing."""
    describer = ScriptedLLM([Described(description="Totals for each group."), LLMError("no answer")])
    designer = ScriptedLLM([intent("One"), intent("Two")])
    author = ScriptedLLM([written(outlines[0]), written(outlines[1])])
    result = run(sales_paths, designer, author, count=2, describer=describer)
    first, second = result.tasks
    assert first.accepted and second.accepted
    words = {c.name: c for c in first.advisory}
    assert words["in_words"].detail == "Totals for each group." and words["in_words"].passed
    assert "not_trivial" in words
    assert not {c.name: c for c in second.advisory}["in_words"].passed
    assert describer.calls[0].prompt == f"Query: {sql_for(outlines[0])}"


def test_a_solver_shown_no_tables_that_still_answers_is_remarked_on(
    sales_paths: tuple[Path, Path], outlines: list[Outline]
) -> None:
    """The stand-in solver answers from the question alone, so the task is flagged as possibly giving itself away."""
    result = run(sales_paths, ScriptedLLM([intent()]), ScriptedLLM([written(outlines[0])]), count=1)
    (task,) = result.tasks
    note = next(c for c in task.advisory if c.name == "not_trivial")
    assert task.accepted and not note.passed and "may give the answer away" in note.detail


def test_the_solver_is_shown_the_tasks_tables_among_distractors_and_never_personal_values(
    sales_paths: tuple[Path, Path], outlines: list[Outline]
) -> None:
    """Tables are listed by name, the task's own not first; category values are shown only to the solver with values."""
    with GraphStore.open(sales_paths[1]) as store:
        outline = next(o for o in outlines if "customers" in o.tables)
        shown = tables_to_show(store, outline)
        with_values = schema_text(store, shown, SolverKind.SCHEMA_WITH_VALUES)
        without = schema_text(store, shown, SolverKind.SCHEMA_ONLY)
        assert tables_to_show(store, outline, limit=len(outline.tables)) == sorted(outline.tables)
    assert set(outline.tables) <= set(shown) and shown == sorted(shown) and len(shown) > len(outline.tables)
    assert "'ENT'" in with_values and "'ENT'" not in without
    assert "Table customers:" in without and "email TEXT" in without
    assert "@example.com" not in with_values


def opened(sales_paths: tuple[Path, Path]):  # noqa: ANN201
    db, store_path = sales_paths
    return GraphStore.open(store_path), connect(ConnectionSettings(type=DatabaseType.SQLITE, database=str(db)))


def test_a_run_taken_in_two_steps_decides_what_the_one_call_decides(
    sales_paths: tuple[Path, Path], outlines: list[Outline]
) -> None:
    """Propose, then work each proposal: the same tasks, the same outcomes, with the same answers from the models."""

    def answers() -> tuple[ScriptedLLM, ScriptedLLM]:
        # The second task is refused once and repaired; the third is never written.
        author = [
            written(outlines[0]),
            Written(question=question_for(outlines[1]), sql="SELECT nothing FROM nowhere"),
            written(outlines[1]),
            LLMError("no answer that fits Written"),
        ]
        return ScriptedLLM([intent("One"), intent("Two"), intent("Three")]), ScriptedLLM(author)

    designer, author = answers()
    whole = run(sales_paths, designer, author, count=3)

    designer, author = answers()
    store, connector = opened(sales_paths)
    with store, connector:
        trying = Trying(connector, scope_from_store(store))
        proposed = propose(store, designer, OutlineOptions(max_filters=1, count=3), trying=trying)
        solver = solver_for(tried_outlines(sales_paths, 16))
        stepped = [pipeline.work_task(p, store, connector, author, solver) for p in proposed.proposals]

    assert [t.status for t in stepped] == [t.status for t in whole.tasks] == ["accepted", "accepted", "not written"]
    assert [len(t.attempts) for t in stepped] == [len(t.attempts) for t in whole.tasks] == [1, 2, 1]
    assert [t.draft.sql if t.draft else None for t in stepped] == [
        t.draft.sql if t.draft else None for t in whole.tasks
    ]
    assert [t.result.rows if t.result else None for t in stepped] == [
        t.result.rows if t.result else None for t in whole.tasks
    ]


def test_a_proposal_stored_as_data_and_read_back_is_worked_to_the_same_task(
    sales_paths: tuple[Path, Path], outlines: list[Outline]
) -> None:
    """A run that carries on works the proposals it stored: nothing is lost in keeping one, and the designer is not
    asked again."""
    store, connector = opened(sales_paths)
    with store, connector:
        designer = ScriptedLLM([intent("Kept")])
        (proposal,) = propose(store, designer, OutlineOptions(max_filters=1, count=1)).proposals
        kept = proposal.model_dump_json()
        read_back = Proposal.model_validate_json(kept)
        assert read_back == proposal and read_back.outline.signature == proposal.outline.signature
        solver = solver_for([proposal.outline])
        first = pipeline.work_task(proposal, store, connector, ScriptedLLM([written(outlines[0])]), solver)
        again = pipeline.work_task(read_back, store, connector, ScriptedLLM([written(outlines[0])]), solver)
    assert first.accepted and again.accepted
    assert (again.draft.question, again.draft.sql, again.result.rows) == (
        first.draft.question,
        first.draft.sql,
        first.result.rows,
    )
    assert len(designer.calls) == 1


def test_a_task_is_stopped_between_attempts_and_nothing_of_it_is_decided(
    sales_paths: tuple[Path, Path], outlines: list[Outline]
) -> None:
    """Told to stop after a refused attempt: the author is not asked again, and the task has no outcome."""
    store, connector = opened(sales_paths)
    proposal = Proposal(outline=outlines[0], title="T", intent="What someone wants.")
    with store, connector:
        solver = solver_for(outlines)
        author = ScriptedLLM([Written(question="A question?", sql="SELECT nothing FROM nowhere"), written(outlines[0])])
        asked: list[bool] = []

        def after_one_attempt() -> bool:
            asked.append(True)
            return len(asked) > 1

        with pytest.raises(RunStopped):
            pipeline.work_task(proposal, store, connector, author, solver, should_stop=after_one_attempt)
        assert len(author.calls) == 1 and len(asked) == 2

        untouched = ScriptedLLM([written(outlines[0])])
        with pytest.raises(RunStopped):
            pipeline.work_task(proposal, store, connector, untouched, solver, should_stop=lambda: True)
        assert untouched.calls == [], "stopped before the first attempt: the author was never asked"
        # Never told to stop, the same task is decided as usual.
        assert pipeline.work_task(proposal, store, connector, untouched, solver, should_stop=lambda: False).accepted


def test_failures_in_a_row_are_counted_across_tasks_and_a_written_task_starts_the_count_again() -> None:
    """Two unwritten tasks, one written, then three unwritten: only the last three stop the run, with the error."""
    proposal = Proposal.model_construct(outline=None, title="T", intent="I")
    unwritten = pipeline.TaskOutcome(
        proposal=proposal, attempts=[pipeline.Attempt(draft=None, error="refused the key")]
    )
    done = pipeline.TaskOutcome(proposal=proposal, attempts=[pipeline.Attempt(draft=object())])  # type: ignore[arg-type]
    failures = pipeline.AuthorFailures()
    said = [failures.after(t) for t in (unwritten, unwritten, done, unwritten, unwritten, unwritten)]
    assert said[:5] == [""] * 5
    assert said[5] == "the author failed 3 times in a row: refused the key"


def test_with_names_kept_no_prompt_names_a_marked_column_and_no_task_joins_on_one(
    sales_paths: tuple[Path, Path], tmp_path: Path
) -> None:
    """The join key is marked as personal data. Shown by default so a join can be written; kept out when asked,
    and then no outline uses a join that the author could not name."""
    db, _ = sales_paths
    key = ("orders", "customer_ref")
    with connect(ConnectionSettings(type=DatabaseType.SQLITE, database=str(db))) as connector:
        build_graph(
            connector, tmp_path / "g", "sales", BuildOptions(decisions=Decisions(marked_columns=frozenset({key})))
        )
    with GraphStore.open(tmp_path / "g") as store:
        shown = draw_outlines(store, OutlineOptions(max_filters=1, count=40))
        hidden = draw_outlines(store, OutlineOptions(max_filters=1, count=40, hide_personal_names=True))

        def joined_on_the_key(outlines_: list[Outline]) -> bool:
            return any(
                key in ((j.from_table, j.from_column), (j.to_table, j.to_column)) for o in outlines_ for j in o.joins
            )

        assert joined_on_the_key(shown.outlines), "by default a marked column may be a join key"
        assert hidden.outlines and not joined_on_the_key(hidden.outlines)

        about_orders = next(o for o in shown.outlines if "orders" in o.tables)
        named = table_context(store, about_orders)
        kept_out = table_context(store, about_orders, hide_personal_names=True)
        assert "customer_ref TEXT (personal data: join on it only)" in named
        assert "orders" in kept_out and "\n  customer_ref" not in kept_out.split("Table orders:")[1].split("Table ")[0]
        for kind in SolverKind:
            if kind is SolverKind.GROUNDED:
                continue
            assert "  customer_ref " in schema_text(store, ["orders"], kind) + " "
            assert "customer_ref" not in schema_text(store, ["orders"], kind, hide_personal_names=True)
        # An excluded column is not personal data: it is still named, for joining.
        assert pipeline.RunOptions(hide_personal_names=True).drawing.hide_personal_names is True
        assert pipeline.RunOptions().drawing.hide_personal_names is False
