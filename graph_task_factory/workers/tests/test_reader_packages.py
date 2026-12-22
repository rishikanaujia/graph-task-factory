"""The reader's answers about a task: its package, and how its tables and joins stand in a graph."""

from __future__ import annotations

import io
import json
import uuid
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from graph_task_factory.engine.models import ConnectionSettings
from graph_task_factory.utils import task_package
from graph_task_factory.utils.task_package import Check, TableState, TaskPackage
from graph_task_factory.workers import stores
from graph_task_factory.workers.tests.test_reader import CONNECTION, TOKEN, build_store, client, data_dir  # noqa: F401

RUN, TASK = uuid.UUID(int=2), uuid.UUID(int=3)
ROWS = tuple((f"course {n}", n) for n in range(250))
RUNS = [
    {"run": 1, "provider": "ollama", "model": "small", "sql": "SELECT 1", "outcome": "matches", "rows": [["secret"]]},
    {"run": 2, "provider": "ollama", "model": "small", "outcome": "the SQL could not be run"},
]


def a_package() -> TaskPackage:
    return TaskPackage(
        id="r-001",
        title="Courses by department",
        question="Which courses does each department teach?",
        sql="SELECT title, credits FROM courses",
        dialect="postgresql",
        shape="join",
        tables=(
            TableState(name="courses", rows=250, checksum="abc", signature="s1"),
            TableState(name="departments", rows=4),
        ),
        snapshot="s-1234567",
        facets={"joins": 1, "difficulty": "medium"},
        columns=("title", "credits"),
        rows=ROWS,
        checks=(
            Check(name="sql_runs", passed=True, detail="It ran.", data={"rows": [["a value from the database"]]}),
            Check(name="solvers_agree", passed=True, detail="2 of 3 agreed.", data={"runs": RUNS, "matched": 2}),
        ),
        advisory=(Check(name="reads_naturally", passed=True, detail="It does.", data={"said": "x"}),),
        attempts=({"question": "Q?", "sql": "SELECT 1", "error": "", "refused_by": "sql_runs", "reason": "No."},),
        provenance={"origin": "generated", "author": "ollama small", "run": "r"},
        outline={
            "shape": "join",
            "root": "courses",
            "tables": ["courses", "departments"],
            "joins": [
                {
                    "from_table": "courses",
                    "from_column": "dept_code",
                    "to_table": "departments",
                    "to_column": "dept_code",
                    "origin": "inferred",
                    "confidence": 0.9,
                }
            ],
            "filters": [
                {
                    "table": "departments",
                    "column": "name",
                    "value": "Physics",
                    "rows": 3,
                    "homes": 1,
                    "spelling": "words",
                }
            ],
            "returns": {"columns": [["courses", "title"]], "function": None, "measure": None, "limit": None},
            "facets": {"joins": 1},
            "signature": "sig",
        },
    )


def written(data_dir: Path, task: uuid.UUID = TASK) -> Path:  # noqa: F811
    folder = stores.package_path(data_dir, CONNECTION, RUN, task)
    task_package.write(folder, a_package())
    return folder


def test_a_package_is_answered_with_what_a_tasks_page_shows_and_only_the_rows_asked_for(
    client: TestClient,  # noqa: F811
    data_dir: Path,  # noqa: F811
) -> None:
    """The question, the SQL, the result's first rows with their total, the checks and solver runs, the outline."""
    written(data_dir)
    answer = client.get(f"/v1/packages/{CONNECTION}/{RUN}/{TASK}", params={"rows": 5})
    assert answer.status_code == 200, answer.text
    package = answer.json()
    assert (package["title"], package["question"]) == (
        "Courses by department",
        "Which courses does each department teach?",
    )
    assert (package["sql"], package["dialect"], package["snapshot"]) == (
        "SELECT title, credits FROM courses",
        "postgresql",
        "s-1234567",
    )
    assert package["columns"] == ["title", "credits"] and package["total_rows"] == 250
    assert package["rows"] == [[f"course {n}", n] for n in range(5)]
    assert package["result_fingerprint"] == task_package.result_hash(("title", "credits"), ROWS)
    assert package["tables"][0] == {"name": "courses", "rows": 250, "checksum": "abc", "signature": "s1"}
    assert package["checks"] == [
        {"name": "sql_runs", "passed": True, "detail": "It ran."},
        {"name": "solvers_agree", "passed": True, "detail": "2 of 3 agreed."},
    ]
    assert package["solver_runs"][0] == {
        "run": 1,
        "provider": "ollama",
        "model": "small",
        "sql": "SELECT 1",
        "outcome": "matches",
    }
    assert package["solver_runs"][1]["sql"] is None
    assert package["attempts"][0]["refused_by"] == "sql_runs"
    assert package["provenance"]["author"] == "ollama small"
    outline = package["outline"]
    assert (outline["root"], outline["tables"]) == ("courses", ["courses", "departments"])
    assert outline["joins"] == [
        {"from_table": "courses", "from_column": "dept_code", "to_table": "departments", "to_column": "dept_code"}
    ]
    # Written with no kind of filter, as every package was before there were kinds: read as a plain one (R17).
    assert outline["filters"] == [
        {
            "table": "departments",
            "column": "name",
            "value": "Physics",
            "rows": 3,
            "kind": "equals",
            "others": [],
            "lookup": "",
            "means": "",
        }
    ]
    # A check's own data is not carried: it can hold rows.
    assert "a value from the database" not in answer.text and "secret" not in answer.text

    assert len(client.get(f"/v1/packages/{CONNECTION}/{RUN}/{TASK}").json()["rows"]) == 200
    assert client.get(f"/v1/packages/{CONNECTION}/{RUN}/{TASK}", params={"rows": 0}).json()["rows"] == []
    assert client.get(f"/v1/packages/{CONNECTION}/{RUN}/{TASK}", params={"rows": 5000}).status_code == 422


def test_a_package_that_is_missing_or_damaged_is_refused_with_the_reason(
    client: TestClient,  # noqa: F811
    data_dir: Path,  # noqa: F811
) -> None:
    """None there: not found. A result that no longer matches its hash, or a file gone: unreadable, and why."""
    missing = client.get(f"/v1/packages/{CONNECTION}/{RUN}/{TASK}")
    assert (missing.status_code, missing.json()["error"]["code"]) == (404, "no_package")

    folder = written(data_dir)
    result = folder / "expected" / "result.json"
    altered = json.loads(result.read_text())
    altered["rows"][0][1] = 999
    result.write_text(json.dumps(altered))
    damaged = client.get(f"/v1/packages/{CONNECTION}/{RUN}/{TASK}")
    assert (damaged.status_code, damaged.json()["error"]["code"]) == (409, "package_unreadable")
    assert "does not match its recorded hash" in damaged.json()["error"]["message"]

    (folder / "evidence.json").unlink()
    gone = client.get(f"/v1/packages/{CONNECTION}/{RUN}/{TASK}")
    assert gone.status_code == 409 and "is missing evidence.json" in gone.json()["error"]["message"]


def test_only_three_ids_name_a_package_and_only_with_the_token(
    client: TestClient,  # noqa: F811
    data_dir: Path,  # noqa: F811
) -> None:
    """A name that is not an id reaches no file. Without the token nothing is answered, whether or not it exists."""
    written(data_dir)
    outside = data_dir / "elsewhere"
    task_package.write(outside, a_package())
    for task in ("..", "elsewhere", "%2e%2e", f"{TASK}/..", "../../elsewhere"):
        answer = client.get(f"/v1/packages/{CONNECTION}/{RUN}/{task}")
        assert answer.status_code in (404, 422), task
        assert "Courses by department" not in answer.text
    for path in (f"/v1/packages/{CONNECTION}/{RUN}/{TASK}", f"/v1/packages/{CONNECTION}/{RUN}/{uuid.uuid4()}"):
        refused = client.get(path, headers={"Authorization": "Bearer wrong"})
        assert (refused.status_code, refused.json()["error"]["code"]) == (401, "not_allowed")


def test_the_state_of_some_tables_is_answered_with_the_joins_among_them(
    client: TestClient,  # noqa: F811
    data_dir: Path,  # noqa: F811
    school_settings: ConnectionSettings,
) -> None:
    """Each table named that the graph has, as the build recorded it; a table it does not have is left out;
    and only joins both of whose ends were named."""
    build = build_store(data_dir, school_settings)
    url = f"/v1/stores/{CONNECTION}/{build}/state"
    answer = client.get(url, params={"table": ["courses", "departments", "no_such_table"]})
    assert answer.status_code == 200, answer.text
    state = answer.json()
    assert state["snapshot"].startswith("s-")
    assert sorted(t["name"] for t in state["tables"]) == ["courses", "departments"]
    assert all(t["rows"] is not None and t["signature"] for t in state["tables"])
    ends = {(j["from_table"], j["to_table"]) for j in state["joins"]}
    assert ends and all(set(pair) <= {"courses", "departments"} for pair in ends)
    assert all("usable" in j for j in state["joins"])

    one = client.get(url, params={"table": ["courses"]}).json()
    assert [t["name"] for t in one["tables"]] == ["courses"]
    assert all(j["from_table"] == j["to_table"] == "courses" for j in one["joins"])
    assert client.get(url).status_code == 422


def names_in(held: bytes) -> list[str]:
    with zipfile.ZipFile(io.BytesIO(held)) as archive:
        assert archive.testzip() is None
        return sorted(archive.namelist())


def test_an_archive_holds_exactly_the_packages_asked_for_as_they_are_on_disk(
    client: TestClient,  # noqa: F811
    data_dir: Path,  # noqa: F811
) -> None:
    """Two packages asked for of three on disk: two folders, each file byte for byte, and a list of them."""
    first, second, third = uuid.UUID(int=11), uuid.UUID(int=12), uuid.UUID(int=13)
    folders = {task: written(data_dir, task) for task in (first, second, third)}
    ids = {
        first: uuid.UUID("aaaaaaaa-0000-0000-0000-000000000001"),
        second: uuid.UUID("bbbbbbbb-0000-0000-0000-000000000002"),
    }
    items = [
        {"connection_id": str(CONNECTION), "run_id": str(RUN), "task_id": str(task), "id": str(ids[task])}
        for task in (first, second)
    ]
    answer = client.post("/v1/archives", json={"items": items})
    assert answer.status_code == 200 and answer.headers["content-type"] == "application/zip"
    one, two = "courses-by-department-aaaaaaaa", "courses-by-department-bbbbbbbb"
    assert names_in(answer.content) == sorted(
        ["tasks.json", *(f"{folder}/{file}" for folder in (one, two) for file in task_package.FILES)]
    )
    with zipfile.ZipFile(io.BytesIO(answer.content)) as archive:
        for file in task_package.FILES:
            assert archive.read(f"{one}/{file}") == (folders[first] / file).read_bytes()
        index = json.loads(archive.read("tasks.json"))
    assert index["format"] == 1 and index["left_out"] == []
    assert index["tasks"][0] == {
        "folder": one,
        "task": str(ids[first]),
        "title": "Courses by department",
        "shape": "join",
        "snapshot": "s-1234567",
    }
    # What was copied is still a package the one module accepts.
    with zipfile.ZipFile(io.BytesIO(answer.content)) as archive:
        archive.extractall(data_dir / "out", [n for n in archive.namelist() if n.startswith(one)])  # noqa: S202
    assert task_package.read(data_dir / "out" / one).question == a_package().question


def test_a_package_that_cannot_be_read_is_left_out_of_many_and_refuses_one_asked_for_alone(
    client: TestClient,  # noqa: F811
    data_dir: Path,  # noqa: F811
) -> None:
    """Of two, one damaged: the archive has the other and says which was left out. Alone and strict: refused."""
    good, bad, absent = uuid.UUID(int=21), uuid.UUID(int=22), uuid.UUID(int=23)
    written(data_dir, good)
    (written(data_dir, bad) / "question.md").unlink()

    def item(task: uuid.UUID) -> dict[str, str]:
        return {"connection_id": str(CONNECTION), "run_id": str(RUN), "task_id": str(task), "id": str(task)}

    answer = client.post("/v1/archives", json={"items": [item(good), item(bad), item(absent)]})
    assert answer.status_code == 200
    with zipfile.ZipFile(io.BytesIO(answer.content)) as archive:
        index = json.loads(archive.read("tasks.json"))
        assert len([n for n in archive.namelist() if n.endswith("question.md")]) == 1
    assert [t["task"] for t in index["tasks"]] == [str(good)]
    assert index["left_out"] == [
        {"task": str(bad), "reason": "Its package could not be read."},
        {"task": str(absent), "reason": "Its package could not be read."},
    ]

    alone = client.post("/v1/archives", json={"items": [item(bad)], "strict": True})
    assert (alone.status_code, alone.json()["error"]["code"]) == (409, "package_unreadable")
    missing = client.post("/v1/archives", json={"items": [item(absent)], "strict": True})
    assert (missing.status_code, missing.json()["error"]["code"]) == (404, "no_package")


def test_an_archive_needs_the_token_and_ids_and_at_least_one_package(
    client: TestClient,  # noqa: F811
    data_dir: Path,  # noqa: F811
) -> None:
    written(data_dir)
    item = {"connection_id": str(CONNECTION), "run_id": str(RUN), "task_id": str(TASK), "id": str(TASK)}
    refused = client.post("/v1/archives", json={"items": [item]}, headers={"Authorization": "Bearer wrong"})
    assert (refused.status_code, refused.json()["error"]["code"]) == (401, "not_allowed")
    assert client.post("/v1/archives", json={"items": []}).status_code == 422
    assert client.post("/v1/archives", json={"items": [item | {"task_id": "../elsewhere"}]}).status_code == 422
    assert client.post("/v1/archives", json={"items": [item] * 501}).status_code == 422


def an_item(task: uuid.UUID, **more: object) -> dict[str, object]:
    return {"connection_id": str(CONNECTION), "run_id": str(RUN), "task_id": str(task), "id": str(task)} | more


def test_packages_are_checked_without_any_of_their_contents_being_sent(
    client: TestClient,  # noqa: F811
    data_dir: Path,  # noqa: F811
) -> None:
    """For each: the hash of its result and the state of its tables. For one missing or damaged: why. Never a
    question, a line of SQL or a row."""
    good, bad, absent = uuid.UUID(int=31), uuid.UUID(int=32), uuid.UUID(int=33)
    written(data_dir, good)
    (written(data_dir, bad) / "task.toml").unlink()
    answer = client.post("/v1/packages/check", json={"items": [an_item(good), an_item(bad), an_item(absent)]})
    assert answer.status_code == 200, answer.text
    first, second, third = answer.json()["checks"]
    assert (
        first["result_fingerprint"] == task_package.result_hash(("title", "credits"), ROWS) and first["problem"] == ""
    )
    assert first["content_fingerprint"] == task_package.content_hash(a_package()) != first["result_fingerprint"]
    assert first["tables"][0] == {"name": "courses", "rows": 250, "checksum": "abc", "signature": "s1"}
    assert (second["result_fingerprint"], second["content_fingerprint"], second["tables"]) == ("", "", [])
    assert second["problem"].startswith("Its package cannot be read:") and "task.toml" in second["problem"]
    assert third["problem"] == "Its package is not on this installation."
    for inside in ("Which courses", "SELECT title", "course 1"):
        assert inside not in answer.text
    assert client.post("/v1/packages/check", json={"items": []}).status_code == 422
    refused = client.post("/v1/packages/check", json={"items": [an_item(good)]}, headers={"Authorization": "Bearer x"})
    assert refused.status_code == 401


def test_a_versions_archive_is_whole_in_order_and_says_what_it_is(
    client: TestClient,  # noqa: F811
    data_dir: Path,  # noqa: F811
) -> None:
    """Folders numbered in the version's order; `version.json` with what the version says of itself and each
    task's revision and result hash; and no `tasks.json`."""
    first, second = uuid.UUID(int=41), uuid.UUID(int=42)
    for task in (first, second):
        written(data_dir, task)
    result, content = task_package.result_hash(("title", "credits"), ROWS), task_package.content_hash(a_package())
    manifest = {"task_set": "Baseline", "version": 2, "fingerprint": "f" * 64}
    items = [an_item(second, expected=content, revision=1), an_item(first, expected=content, revision=3)]
    answer = client.post("/v1/archives", json={"items": items, "manifest": manifest})
    assert answer.status_code == 200, answer.text
    with zipfile.ZipFile(io.BytesIO(answer.content)) as archive:
        names = archive.namelist()
        said = json.loads(archive.read("version.json"))
    folders = [f"001-courses-by-department-{str(second)[:8]}", f"002-courses-by-department-{str(first)[:8]}"]
    assert sorted({n.split("/")[0] for n in names if "/" in n}) == folders and "tasks.json" not in names
    assert (said["task_set"], said["version"], said["fingerprint"], said["format"]) == ("Baseline", 2, "f" * 64, 1)
    assert [(t["place"], t["folder"], t["task"], t["revision"], t["result_sha256"]) for t in said["tasks"]] == [
        (1, folders[0], str(second), 1, result),
        (2, folders[1], str(first), 3, result),
    ]
    assert "left_out" not in said


def test_a_versions_archive_is_refused_when_a_package_is_missing_damaged_or_not_as_recorded(
    client: TestClient,  # noqa: F811
    data_dir: Path,  # noqa: F811
) -> None:
    """A version with a task missing or altered is not that version: nothing is left out, the archive fails."""
    good, bad, absent = uuid.UUID(int=51), uuid.UUID(int=52), uuid.UUID(int=53)
    written(data_dir, good)
    (written(data_dir, bad) / "question.md").unlink()
    result = task_package.content_hash(a_package())
    manifest = {"task_set": "Baseline", "version": 1}

    def asked(*items: dict[str, object]) -> tuple[int, str]:
        answer = client.post("/v1/archives", json={"items": list(items), "manifest": manifest})
        return answer.status_code, answer.json()["error"]["code"]

    assert asked(an_item(good, expected=result), an_item(bad, expected=result)) == (409, "package_unreadable")
    assert asked(an_item(good, expected=result), an_item(absent, expected=result)) == (404, "no_package")
    assert asked(an_item(good, expected="another-hash")) == (409, "package_changed")
    whole = client.post("/v1/archives", json={"items": [an_item(good, expected=result)], "manifest": manifest})
    assert whole.status_code == 200


def test_a_package_whose_question_or_sql_was_altered_is_not_the_one_a_version_recorded(
    client: TestClient,  # noqa: F811
    data_dir: Path,  # noqa: F811
) -> None:
    """The result is as it was and still matches its own hash, so the package reads; but the question, or the
    SQL, is another. A version's archive is refused for either."""
    recorded = task_package.content_hash(a_package())
    manifest = {"task_set": "Baseline", "version": 1}
    for file, other in (("question.md", "Another question?\n"), ("solution/query.sql", "SELECT 1\n")):
        task = uuid.uuid4()
        folder = written(data_dir, task)
        asked = {"items": [an_item(task, expected=recorded)], "manifest": manifest}
        assert client.post("/v1/archives", json=asked).status_code == 200, file
        (folder / file).write_text(other)
        altered = client.post("/v1/archives", json=asked)
        assert (altered.status_code, altered.json()["error"]["code"]) == (409, "package_changed"), file
        # Without a version to hold it to, the same package is still a package, and is given.
        assert client.post("/v1/archives", json={"items": [an_item(task)], "strict": True}).status_code == 200


def an_export(items: list[dict], **changed: object) -> dict:
    asked: dict = {
        "items": items,
        "format": "records",
        "db_id": "school",
        "source": {"kind": "a frozen version of a task set", "set": "Baseline", "version": 2, "fingerprint": "f" * 64},
        "made_at": "2026-12-09T12:00:00+00:00",
    }
    return asked | changed


def test_an_export_of_a_version_is_records_results_and_the_tables_described_from_the_graph(
    client: TestClient,  # noqa: F811
    data_dir: Path,  # noqa: F811
    school_settings: ConnectionSettings,
) -> None:
    """One record for each task in the version's order, named by task and revision; each result beside it;
    what the export is; and the tables the tasks read, from the graph named, with no stored value."""
    first, second = uuid.UUID(int=41), uuid.UUID(int=42)
    for task in (first, second):
        written(data_dir, task)
    build = build_store(data_dir, school_settings)
    content = task_package.content_hash(a_package())
    items = [an_item(second, expected=content, revision=1), an_item(first, expected=content, revision=3)]
    answer = client.post("/v1/exports", json=an_export(items, build_id=str(build)))
    assert answer.status_code == 200, answer.text
    assert answer.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(answer.content)) as archive:
        assert archive.namelist() == ["export.json", "tasks.jsonl", "results.jsonl", "schema.json", "README.md"]
        said = json.loads(archive.read("export.json"))
        records = [json.loads(line) for line in archive.read("tasks.jsonl").decode().splitlines()]
        results = [json.loads(line) for line in archive.read("results.jsonl").decode().splitlines()]
        schema = json.loads(archive.read("schema.json"))
        described = archive.read("schema.json").decode()
    assert [(r["id"], r["revision"], r["db_id"]) for r in records] == [
        (f"{second}-r1", 1, "school"),
        (f"{first}-r3", 3, "school"),
    ]
    assert records[0]["sql"] == "SELECT title, credits FROM courses" and records[0]["solver_agreement"] == "2 of 2"
    assert [r["id"] for r in results] == [r["id"] for r in records] and len(results[0]["rows"]) == 250
    assert (said["format"], said["tasks"], said["left_out"], said["source"]["fingerprint"]) == (
        "records",
        2,
        [],
        "f" * 64,
    )
    assert said["source"]["tables_described"] == "Yes, from the connection's graph as it is now."
    assert [t["name"] for t in schema["tables"]] == ["courses", "departments"] and schema["holds_values"] is False
    assert all(t["in_graph"] and t["columns"] for t in schema["tables"])
    assert "Physics" not in described and "Mathematics" not in described


def test_an_export_leaves_out_what_it_is_asked_to_and_is_still_made_without_a_graph(
    client: TestClient,  # noqa: F811
    data_dir: Path,  # noqa: F811
) -> None:
    """Without SQL and results the archive holds questions and no value of a result; with no graph, or one
    that is gone, it has no description of the tables and says why."""
    written(data_dir)
    asked = an_export([an_item(TASK, revision=1)], format="bird", sql=False, results=False)
    answer = client.post("/v1/exports", json=asked)
    assert answer.status_code == 200, answer.text
    with zipfile.ZipFile(io.BytesIO(answer.content)) as archive:
        assert archive.namelist() == ["export.json", "tasks.jsonl", "README.md"]
        said = json.loads(archive.read("export.json"))
        everything = b"".join(archive.read(name) for name in archive.namelist()).decode()
    assert said["left_out"] == ["reference SQL", "expected results"]
    assert said["source"]["tables_described"] == "No: the connection has no graph now."
    assert "SELECT title" not in everything and "course 1" not in everything

    gone = client.post("/v1/exports", json=asked | {"build_id": str(uuid.uuid4())})
    assert gone.status_code == 200
    with zipfile.ZipFile(io.BytesIO(gone.content)) as archive:
        said = json.loads(archive.read("export.json"))
    assert said["source"]["tables_described"] == "No: the connection's graph could not be read."


def test_an_export_is_refused_whole_for_a_package_missing_damaged_or_not_as_recorded_and_for_a_choice_that_is_not_one(
    client: TestClient,  # noqa: F811
    data_dir: Path,  # noqa: F811
) -> None:
    """A version with a task missing or altered is not that version; the refusal quotes nothing of a package.
    A format or a database name that is not one is refused, and so is a request without the token."""
    good, bad, absent = uuid.UUID(int=51), uuid.UUID(int=52), uuid.UUID(int=53)
    written(data_dir, good)
    (written(data_dir, bad) / "task.toml").unlink()
    content = task_package.content_hash(a_package())
    for items, code in (
        ([an_item(good, expected=content), an_item(absent)], "no_package"),
        ([an_item(good, expected=content), an_item(bad)], "package_unreadable"),
        ([an_item(good, expected="0" * 64)], "package_changed"),
    ):
        answer = client.post("/v1/exports", json=an_export(items))
        assert answer.status_code in (404, 409) and answer.json()["error"]["code"] == code
        assert "task.toml" not in answer.text and "Which courses" not in answer.text
    for changed in ({"format": "csv"}, {"db_id": "not a name"}):
        answer = client.post("/v1/exports", json=an_export([an_item(good)], **changed))
        assert (answer.status_code, answer.json()["error"]["code"]) == (422, "invalid_export")
    assert client.post("/v1/exports", json=an_export([])).status_code == 422
    refused = client.post("/v1/exports", json=an_export([an_item(good)]), headers={"Authorization": "Bearer x"})
    assert refused.status_code == 401
