"""What the engine bounds, each found by the security review to grow without one (docs/SECURITY_REVIEW.md)."""

from __future__ import annotations

import json
import socket
import threading
import time

import httpx
import pytest
from pydantic import ValidationError

from graph_task_factory.engine.checks import every_clause_matters
from graph_task_factory.engine.connectors.base import MAX_RESULT_CHARACTERS, held_to_size
from graph_task_factory.engine.connectors.mysql import _covers
from graph_task_factory.engine.connectors.postgres import cut_socket
from graph_task_factory.engine.errors import ConnectorError, LLMError
from graph_task_factory.engine.graph import joins, roles
from graph_task_factory.engine.llm.base import MAX_REPLY_BYTES
from graph_task_factory.engine.llm.structured import extract_json
from graph_task_factory.engine.models import QueryResult
from graph_task_factory.engine.stages.author import Written
from graph_task_factory.engine.stages.propose import Intent


def quickly(work, seconds: float = 0.5) -> object:  # noqa: ANN001
    began = time.perf_counter()
    done = work()
    assert time.perf_counter() - began < seconds, f"took {time.perf_counter() - began:.2f}s"
    return done


def test_a_long_run_of_digits_is_judged_at_once_and_numbers_are_still_numbers() -> None:
    """A megabyte of digits and a letter took the old pattern about an hour. And a value longer than any kept
    is not looked at to decide a column's shape."""
    quickly(lambda: roles._NUMBER.match("1" * 1_000_000 + "x"))
    assert [bool(roles._NUMBER.match(v)) for v in ("12", "-3.5", ".5", "7.", "1.2.3", "x1", "+0")] == [
        True, True, True, True, False, False, True,
    ]  # fmt: skip
    long_ones = ["9" * 300] * 10
    assert roles._share(long_ones, roles._NUMBER) == 0.0


def test_a_code_fence_is_taken_off_a_reply_at_once_whatever_follows_its_opening() -> None:
    """Twenty thousand new lines after the fence took the old pattern hours. The answer inside is as before."""
    quickly(lambda: extract_json("```json\n" + "\n" * 20_000 + '{"a": 1}\n```'))
    assert extract_json('```json\n{"a": 1}\n```') == '{"a": 1}'
    assert extract_json('```JSON {"a": 2} ```') == '{"a": 2}'
    assert extract_json('<think>hm</think>\n```\n{"b": 3}\n```') == '{"b": 3}'
    assert extract_json('Sure: {"c": 4}') == '{"c": 4}'


def test_a_grant_on_a_pattern_of_many_wildcards_is_matched_at_once() -> None:
    """Ten runs of % against sixty letters did not finish; MySQL's own meaning of % and _ and \\ is kept."""
    assert quickly(lambda: _covers("`%a%a%a%a%a%a%a%a%a%a%b`", True, "a" * 60)) is False
    assert _covers("`sh%p`", True, "shop") and _covers("`sh_p`", True, "shop") and _covers("`%`", True, "x")
    assert _covers("`sh\\_p`", True, "sh_p") and not _covers("`sh\\_p`", True, "shop")
    assert _covers("`a%b`", True, "ab") and not _covers("`a%b`", True, "ac") and _covers("`dw`", False, "dw")


def test_only_the_strongest_pairs_of_columns_sharing_values_are_proposed_as_joins() -> None:
    """A database whose columns all hold the same few values had a candidate for every two of them."""
    shared = {(("t", f"a{n}"), ("u", f"b{n}")): 5 + n % 7 for n in range(joins.MAX_VALUE_CANDIDATES + 300)}
    distinct = {ref: 5 for pair in shared for ref in pair}
    found = joins.value_candidates(shared, distinct, set())
    assert len(found) == joins.MAX_VALUE_CANDIDATES
    kept = {shared[(c.a, c.b)] for c in found}
    assert min(kept) >= max(shared.values()) - 6 and 11 in kept


def test_a_result_holding_more_than_a_task_could_is_refused() -> None:
    """Five hundred rows is the bound on rows; one cell of a long text made a package of any size."""
    ordinary = QueryResult(columns=("a", "b"), rows=tuple((n, "x" * 100) for n in range(500)))
    assert held_to_size(ordinary) is ordinary
    with pytest.raises(ConnectorError, match="more than a task's result may hold"):
        held_to_size(QueryResult(columns=("a",), rows=(("y" * (MAX_RESULT_CHARACTERS + 1),),)))


def test_sql_with_more_conditions_than_are_checked_one_by_one_fails_the_check() -> None:
    """Each condition is a query and a copy of the statement: past the bound, the check is not carried out,
    and so it fails, saying why."""
    from graph_task_factory.engine.checks.base import Context, Draft
    from graph_task_factory.engine.checks.base import Scope as CheckScope
    from graph_task_factory.engine.models import DatabaseType

    conditions = " AND ".join(f"amount <> {n}" for n in range(every_clause_matters.MAX_CONDITIONS + 1))
    scope = CheckScope(database_type=DatabaseType.SQLITE, tables={"orders": {"amount"}}, personal=set(), joins=[])
    context = Context(connector=None, scope=scope, outline=None, solver=None, solver_schema="")  # type: ignore[arg-type]
    result = every_clause_matters.check(
        Draft(question="Q?", sql=f"SELECT amount FROM orders WHERE {conditions}"), context
    )
    assert not result.passed and f"at most {every_clause_matters.MAX_CONDITIONS} are checked" in result.detail


def test_a_connection_that_stops_answering_is_cut_from_this_side() -> None:
    """Shutting the socket down from another thread makes a read blocked on it return at once."""
    ours, theirs = socket.socketpair()
    got: list[bytes] = []
    reading = threading.Thread(target=lambda: got.append(ours.recv(10)))
    reading.start()
    time.sleep(0.1)
    assert reading.is_alive()
    cut_socket(ours.fileno())
    reading.join(timeout=2)
    assert not reading.is_alive() and got == [b""]
    ours.close()
    theirs.close()


def test_a_models_answer_is_held_to_what_a_person_may_write_and_a_huge_reply_is_refused() -> None:
    """A question, SQL, title or intent longer than an edit may be is no answer. A reply past the bound is not
    read as JSON at all."""
    with pytest.raises(ValidationError):
        Written(question="Q" * 4001, sql="SELECT 1")
    with pytest.raises(ValidationError):
        Written(question="Q?", sql="S" * 20_001)
    with pytest.raises(ValidationError):
        Intent(title="T" * 201, intent="x", would_anyone_ask=True)
    from graph_task_factory.engine.llm.ollama import OllamaClient

    huge = b'{"message": {"content": "' + b"x" * MAX_REPLY_BYTES + b'"}}'
    transport = httpx.MockTransport(lambda _request: httpx.Response(200, content=huge))
    client = OllamaClient(base_url="http://ollama.test", model="m", transport=transport)
    with pytest.raises(LLMError, match="larger than"):
        client.generate(system="s", prompt="p", schema=Written)


def test_no_schema_sent_to_a_model_holds_a_length_but_a_long_answer_is_still_refused() -> None:
    """Ollama turns a schema into a grammar and refuses a field of thousands of characters with HTTP 500, so
    no length is sent; the bound is kept where the answer is validated."""
    import pydantic

    from graph_task_factory.engine.llm import structured
    from graph_task_factory.engine.stages.author import Written
    from graph_task_factory.engine.stages.propose import Intent

    for schema in (Written, Intent):
        assert "maxLength" not in json.dumps(structured.json_schema(schema))
        assert "maxLength" in json.dumps(schema.model_json_schema())
    with pytest.raises(pydantic.ValidationError):
        Intent.model_validate({"title": "x" * 201, "intent": "a question"})
