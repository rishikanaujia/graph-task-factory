"""The engine's data models refuse what they do not describe, and keep secrets."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from graph_task_factory.engine.models import ColumnInfo, ConnectionSettings, DatabaseType, DataType, TableInfo


def _column(**changes: object) -> dict:
    return {
        "name": "id",
        "data_type": "integer",
        "native_type": "int",
        "nullable": False,
        "position": 1,
    } | changes


def test_an_unknown_field_is_refused() -> None:
    """A value with a field the model does not have is an error, not ignored."""
    with pytest.raises(ValidationError):
        ColumnInfo.model_validate(_column(comment="extra"))


def test_an_unknown_data_type_is_refused() -> None:
    """A connector must map every native type to a DataType; nothing else is accepted."""
    with pytest.raises(ValidationError):
        ColumnInfo.model_validate(_column(data_type="varchar"))


def test_a_model_cannot_be_changed_after_it_is_made() -> None:
    """What was read from a database is not altered afterwards."""
    column = ColumnInfo.model_validate(_column())
    with pytest.raises(ValidationError):
        column.name = "other"  # type: ignore[misc]


def test_a_password_is_not_shown_when_settings_are_printed() -> None:
    """Printing or logging connection settings never reveals the password."""
    settings = ConnectionSettings(type=DatabaseType.MYSQL, database="dw", user="reader", password="hunter2-secret")
    assert "hunter2-secret" not in repr(settings)
    assert "hunter2-secret" not in str(settings)
    assert "hunter2-secret" not in settings.model_dump_json()
    assert settings.password.get_secret_value() == "hunter2-secret"


def test_a_row_count_is_an_estimate_unless_said_otherwise() -> None:
    """A table's count is not treated as exact by default: an estimated 0 is not 'empty'."""
    table = TableInfo(name="t", is_view=False, columns=(), row_count=0)
    assert table.row_count_exact is False


def test_a_timeout_must_be_positive() -> None:
    """No setting can remove the limit on a query's time."""
    with pytest.raises(ValidationError):
        ConnectionSettings(type=DatabaseType.SQLITE, database="x", query_timeout_sec=0)
    assert DataType("text") is DataType.TEXT
