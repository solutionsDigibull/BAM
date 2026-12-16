"""Masters writers on the joined customer command (ADMIN role, tenant-context lease). Not mounted by
default: a route uses these only when `app.state.joined_commands` is set (see
`identity/joined_runtime.py`).

Every business step runs under `operation_correlation`, so the business audit rows carry the
command's operation id (the same id as the command's own audit row and journal). Lost races are
precise 409s raised from inside the callback (`conflict_scope`, a savepoint). Entry commands return
the entry id: the route re-reads the DTO through its READ session after the commit."""

import uuid
from collections.abc import Callable
from typing import Any

from sbam_contracts.masters import MasterType
from sbam_contracts.masters_api import MasterEntryCreate, MasterVersionCreate
from sbam_contracts.masters_v03 import MasterList
from sbam_contracts.rules_workspace import RuleSettingDoc
from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser
from sbam_api.core.joined_command import run_joined
from sbam_api.core.logging import operation_correlation
from sbam_api.identity.joined_runtime import JoinedCommandRuntime
from sbam_api.masters import (
    bulk,
    documents,
    exporter,
    lists,
    rule_settings,
    rules_hygiene,
    rules_service,
    samples,
    service,
)


def _run[T](
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    command: str,
    payload: Any,
    key: str | None,
    step: Callable[[Session], T],
) -> T:
    operation = key or "op-" + uuid.uuid4().hex

    def business(session: Session) -> T:
        with operation_correlation(operation):
            return step(session)

    return run_joined(runtime, user, business, command=command, payload=payload, key=operation)


def bulk_rows_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    master_type: Any,
    body: Any,
    project_id: uuid.UUID | None,
    key: str | None,
) -> Any:
    return _run(
        runtime,
        user,
        "master_bulk",
        [master_type.value, body.model_dump(mode="json"), str(project_id) if project_id else None],
        key,
        lambda s: bulk.bulk_rows(s, user, master_type, body, project_id, in_command=True),
    )


def export_via_runtime(
    runtime: JoinedCommandRuntime, user: CurrentUser, project_id: uuid.UUID | None, key: str | None
) -> Any:
    """The masters export (egress) as a joined ADMIN command: authorization (acr 2, session,
    binding,
    lease) is decided BEFORE any workbook is built, and the `MASTERS_EXPORTED` audit commits with
    the lease and journal.
    """
    return _run(
        runtime, user, "master_export", [str(project_id) if project_id else None], key,
        lambda s: exporter.export(s, user, project_id, in_command=True),
    )  # fmt: skip


def load_samples_via_runtime(
    runtime: JoinedCommandRuntime, user: CurrentUser, key: str | None
) -> Any:
    return _run(
        runtime,
        user,
        "master_samples_load",
        [],
        key,
        lambda s: samples.load_samples(s, user, in_command=True),
    )


def reroute_document_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    document_id: uuid.UUID,
    master_type: MasterType,
    master_entry_id: Any,
    if_match: str | None,
    key: str | None,
) -> Any:
    """`reroute` ends with one `session.commit()` (adapted to a flush by the command)."""
    operation = key or "op-" + uuid.uuid4().hex

    def business(session: Session) -> Any:
        with operation_correlation(operation):
            return documents.reroute(
                session, user, document_id, master_type, master_entry_id, if_match
            )

    return run_joined(
        runtime,
        user,
        business,
        command="master_document_reroute",
        payload=[str(document_id), master_type.value, str(master_entry_id), if_match],
        key=operation,
        commit_as_flush=True,
    )


def put_list_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    key_: str,
    body: MasterList,
    if_match: str | None,
    key: str | None,
) -> tuple[MasterList, int]:
    return _run(
        runtime,
        user,
        "master_list_put",
        [key_, body.model_dump(mode="json"), if_match],
        key,
        lambda s: lists.apply_put_list(s, user, key_, body, if_match, in_command=True),
    )


def put_setting_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    key_: str,
    body: dict[str, Any],
    if_match: str | None,
    key: str | None,
) -> tuple[RuleSettingDoc, int]:
    return _run(
        runtime,
        user,
        "rule_setting_put",
        [key_, body, if_match],
        key,
        lambda s: rule_settings.apply_put_setting(s, user, key_, body, if_match, in_command=True),
    )


def create_entry_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    master_type: MasterType,
    body: MasterEntryCreate,
    key: str | None,
) -> uuid.UUID:
    return _run(
        runtime,
        user,
        "master_entry_create",
        [master_type.value, body.model_dump(mode="json")],
        key,
        lambda s: service.apply_create_entry(s, user, master_type, body, in_command=True)[0].id,
    )


def new_version_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    master_type: MasterType,
    entry_id: uuid.UUID,
    body: MasterVersionCreate,
    if_match: str | None,
    key: str | None,
) -> uuid.UUID:
    return _run(
        runtime,
        user,
        "master_version_create",
        [master_type.value, str(entry_id), body.model_dump(mode="json"), if_match],
        key,
        lambda s: (
            service.apply_new_version(
                s, user, master_type, entry_id, body, if_match, in_command=True
            )[0].id
        ),
    )


def retire_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    master_type: MasterType,
    entry_id: uuid.UUID,
    if_match: str | None,
    key: str | None,
) -> uuid.UUID:
    return _run(
        runtime,
        user,
        "master_entry_retire",
        [master_type.value, str(entry_id), if_match],
        key,
        lambda s: (
            service.apply_retire_entry(s, user, master_type, entry_id, if_match, in_command=True)[
                0
            ].id
        ),
    )


def approve_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    entry_id: uuid.UUID,
    if_match: str | None,
    key: str | None,
) -> uuid.UUID:
    return _run(
        runtime,
        user,
        "rule_approve",
        [str(entry_id), if_match],
        key,
        lambda s: rules_service.apply_approve(s, user, entry_id, if_match, in_command=True)[0].id,
    )


def reject_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    entry_id: uuid.UUID,
    reason: str,
    if_match: str | None,
    key: str | None,
) -> uuid.UUID:
    return _run(
        runtime,
        user,
        "rule_reject",
        [str(entry_id), reason, if_match],
        key,
        lambda s: (
            rules_service.apply_reject(s, user, entry_id, reason, if_match, in_command=True)[0].id
        ),
    )


def merge_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    entry_id: uuid.UUID,
    into: str,
    if_match: str | None,
    key: str | None,
) -> uuid.UUID:
    return _run(
        runtime,
        user,
        "rule_merge",
        [str(entry_id), into, if_match],
        key,
        lambda s: (
            rules_hygiene.apply_merge(s, user, entry_id, into, if_match, in_command=True)[0].id
        ),
    )


def dismiss_via_runtime(
    runtime: JoinedCommandRuntime, user: CurrentUser, a: str, b: str, key: str | None
) -> None:
    def step(session: Session) -> None:
        rules_hygiene.apply_dismiss(session, user, a, b)

    _run(runtime, user, "rule_duplicate_dismiss", [a, b], key, step)
