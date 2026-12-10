"""Admin License & Payments (#1246). The router only maps HTTP onto these.

* The tenant comes from the caller's token, never from the body.
* The ETag is the row's `row_version`; a tenant that never saved has no row and reads as version 0,
  so the first PUT sends `If-Match: "0"` like any other write.
* A PUT replaces every row (a row left out is deleted) and writes a LICENSES_UPDATED audit row
  with the rows before and after. A record only: nothing is billed or sent.
"""

from typing import Any

from sbam_contracts.admin_licenses import Licenses, LicensesView
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from sbam_api.admin_licenses.models import TenantLicenses
from sbam_api.admin_licenses.repository import LicensesRepository
from sbam_api.audit.repository import record
from sbam_api.core.auth import CurrentUser
from sbam_api.core.conventions import check_if_match
from sbam_api.core.logging import correlation_id_var
from sbam_api.db.repository import StaleRowVersion


def get(session: Session, user: CurrentUser) -> tuple[LicensesView, int]:
    """The view and the row version for the ETag (0 while no row exists)."""
    repo = LicensesRepository(session, user.context())
    rows, is_default = repo.current()
    row = repo.row()
    return LicensesView(rows=rows, is_default=is_default), (0 if row is None else row.row_version)


def put(
    session: Session, user: CurrentUser, body: Licenses, if_match: str | None
) -> tuple[LicensesView, int]:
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
    body: Licenses,
    if_match: str | None,
    correlation_id: str | None = None,
    savepoint: bool = False,
) -> tuple[LicensesView, int]:
    """The change and its audit row, NO commit (the caller's transaction owns it). The first-save
    race (both saw "no row"): with `savepoint` (the joined command) the insert runs in a savepoint
    and the loser is a precise 412, the outer transaction untouched; without it (the direct path,
    whose write guard takes its credential receipt at the first write, on a non-nested root) the
    caller maps the IntegrityError. `correlation_id`: the joined command's operation id."""
    repo = LicensesRepository(session, user.context())
    row = repo.row(for_update=True)  # two admins saving at once take turns
    check_if_match(if_match, 0 if row is None else row.row_version)
    before: list[dict[str, Any]] | None = None if row is None else list(row.rows)
    after = [r.model_dump(mode="json") for r in body.rows]
    if row is not None and before == after:
        return LicensesView(rows=body.rows, is_default=False), row.row_version  # nothing to do
    if row is None and savepoint:
        try:
            with session.begin_nested():
                row = repo.add(TenantLicenses(rows=after, created_by=str(user.user_id)))
        except IntegrityError:  # the other writer's insert won
            raise StaleRowVersion() from None
    elif row is None:
        row = repo.add(TenantLicenses(rows=after, created_by=str(user.user_id)))
    else:
        row.rows = after
        repo.update(row, row.row_version)
    record(
        session,
        tenant_id=row.tenant_id,
        actor_id=str(user.user_id),
        action="LICENSES_UPDATED",
        entity_type="tenant_licenses",
        entity_id=str(row.id),
        before=None if before is None else {"rows": before},
        after={"rows": after},
        correlation_id=correlation_id or correlation_id_var.get() or "unknown",
    )
    session.flush()
    session.refresh(row)
    return LicensesView(rows=body.rows, is_default=False), row.row_version
