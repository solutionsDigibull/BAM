"""Admin System Settings (#1235). The router only maps HTTP onto these.

* The tenant comes from the caller's token, never from the body.
* The ETag is the row's `row_version`; a tenant that never saved has no row and reads as version 0,
  so the first PUT sends `If-Match: "0"` like any other write.
* A PUT replaces every row (a row left out is deleted). `updated` is the server's: today
  (dd-mm-yyyy, UTC) for a row that is new or whose cells changed, the stored date otherwise. It
  writes a SYSTEM_SETTINGS_UPDATED audit row with the rows before and after.
"""

from datetime import UTC, datetime
from typing import Any

from sbam_contracts.admin_settings import SettingRow, SystemSettings, SystemSettingsView
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from sbam_api.admin_settings.models import TenantSystemSettings
from sbam_api.admin_settings.repository import SystemSettingsRepository
from sbam_api.audit.repository import record
from sbam_api.core.auth import CurrentUser
from sbam_api.core.conventions import check_if_match
from sbam_api.core.logging import correlation_id_var
from sbam_api.db.repository import StaleRowVersion


def today() -> str:
    return datetime.now(UTC).strftime("%d-%m-%Y")


def _cells(row: SettingRow) -> dict[str, Any]:
    return row.model_dump(exclude={"updated"})


def stamped(rows: list[SettingRow], before: list[SettingRow]) -> list[SettingRow]:
    """`rows` with `updated` set: kept for an unchanged row, today for a new or changed one."""
    old = {r.id: r for r in before}
    now = today()
    out: list[SettingRow] = []
    for row in rows:
        prior = old.get(row.id)
        keep = prior is not None and _cells(prior) == _cells(row)
        out.append(row.model_copy(update={"updated": prior.updated if keep and prior else now}))
    return out


def get(session: Session, user: CurrentUser) -> tuple[SystemSettingsView, int]:
    """The view and the row version for the ETag (0 while no row exists)."""
    repo = SystemSettingsRepository(session, user.context())
    rows, is_default = repo.current()
    row = repo.row()
    return SystemSettingsView(rows=rows, is_default=is_default), (
        0 if row is None else row.row_version
    )


def put(
    session: Session, user: CurrentUser, body: SystemSettings, if_match: str | None
) -> tuple[SystemSettingsView, int]:
    try:
        out = apply_put(session, user, body, if_match)
        session.commit()
    except IntegrityError:  # both saw "no row"; the other writer's insert won
        session.rollback()
        raise StaleRowVersion() from None
    return out


def apply_put(
    session: Session,
    user: CurrentUser,
    body: SystemSettings,
    if_match: str | None,
    correlation_id: str | None = None,
    savepoint: bool = False,
) -> tuple[SystemSettingsView, int]:
    """The change and its audit row, NO commit (the caller's transaction owns it). The first-save
    race (both saw "no row"): with `savepoint` (the joined command) the insert runs in a savepoint
    and the loser is a precise 412, the outer transaction untouched; without it (the direct path,
    whose write guard takes its credential receipt at the first write, on a non-nested root) the
    caller maps the IntegrityError. `correlation_id`: the joined command's operation id."""
    repo = SystemSettingsRepository(session, user.context())
    row = repo.row(for_update=True)  # two admins saving at once take turns
    check_if_match(if_match, 0 if row is None else row.row_version)
    current, _ = repo.current()
    rows = stamped(body.rows, current)
    before: list[dict[str, Any]] | None = None if row is None else list(row.rows)
    after = [r.model_dump(mode="json") for r in rows]
    if row is not None and before == after:
        return SystemSettingsView(rows=rows, is_default=False), row.row_version  # nothing to do
    if row is None and savepoint:
        try:
            with session.begin_nested():
                row = repo.add(TenantSystemSettings(rows=after, created_by=str(user.user_id)))
        except IntegrityError:  # the other writer's insert won
            raise StaleRowVersion() from None
    elif row is None:
        row = repo.add(TenantSystemSettings(rows=after, created_by=str(user.user_id)))
    else:
        row.rows = after
        repo.update(row, row.row_version)
    record(
        session,
        tenant_id=row.tenant_id,
        actor_id=str(user.user_id),
        action="SYSTEM_SETTINGS_UPDATED",
        entity_type="tenant_system_settings",
        entity_id=str(row.id),
        before=None if before is None else {"rows": before},
        after={"rows": after},
        correlation_id=correlation_id or correlation_id_var.get() or "unknown",
    )
    session.flush()
    session.refresh(row)
    return SystemSettingsView(rows=rows, is_default=False), row.row_version
