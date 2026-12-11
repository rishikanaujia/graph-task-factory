"""A workspace's settings, read and written. A workspace that has chosen nothing has the defaults.

Nothing here commits.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from graph_task_factory.dal.models import WorkspaceRunSettings, WorkspaceSettings
from graph_task_factory.utils.personal_data import PersonalDataSettings


def personal_data(db: Session, workspace_id: uuid.UUID) -> PersonalDataSettings:
    """How the workspace has personal data recognised: what its owner chose, or the defaults."""
    row = db.get(WorkspaceSettings, workspace_id)
    if row is None:
        return PersonalDataSettings()
    return PersonalDataSettings(
        detect=row.detect_personal_data,
        name_words=tuple(row.personal_data_words),
        by_values=row.personal_data_by_values,
        hide_names=row.hide_personal_data_names,
        join_keys=row.personal_data_join_keys,
    )


def set_personal_data(
    db: Session, workspace_id: uuid.UUID, chosen: PersonalDataSettings, by: uuid.UUID | None, at: datetime
) -> None:
    values = {
        "detect_personal_data": chosen.detect,
        "personal_data_words": list(chosen.name_words),
        "personal_data_by_values": chosen.by_values,
        "hide_personal_data_names": chosen.hide_names,
        "personal_data_join_keys": chosen.join_keys,
        "changed_by": by,
        "changed_at": at,
    }
    db.execute(
        insert(WorkspaceSettings)
        .values(workspace_id=workspace_id, **values)
        .on_conflict_do_update(index_elements=[WorkspaceSettings.workspace_id], set_=values)
    )
    db.flush()
    db.expire_all()


@dataclass(frozen=True)
class RunSettings:
    """A workspace's choices about runs. With no row: nothing chosen, and no rule."""

    # role -> {"provider": ..., "model": ...}, only for roles the workspace chose.
    role_models: dict[str, dict[str, str]] = field(default_factory=dict)
    local_only: bool = False
    # What the start form begins with, for what the workspace set: count, shapes, max_joins, repairs.
    defaults: dict[str, Any] = field(default_factory=dict)


def run_settings(db: Session, workspace_id: uuid.UUID) -> RunSettings:
    row = db.get(WorkspaceRunSettings, workspace_id)
    if row is None:
        return RunSettings()
    return RunSettings(role_models=dict(row.role_models), local_only=row.local_only, defaults=dict(row.run_defaults))


def set_run_settings(
    db: Session, workspace_id: uuid.UUID, chosen: RunSettings, by: uuid.UUID | None, at: datetime
) -> None:
    values = {
        "role_models": chosen.role_models,
        "local_only": chosen.local_only,
        "run_defaults": chosen.defaults,
        "changed_by": by,
        "changed_at": at,
    }
    db.execute(
        insert(WorkspaceRunSettings)
        .values(workspace_id=workspace_id, **values)
        .on_conflict_do_update(index_elements=[WorkspaceRunSettings.workspace_id], set_=values)
    )
    db.flush()
    db.expire_all()
