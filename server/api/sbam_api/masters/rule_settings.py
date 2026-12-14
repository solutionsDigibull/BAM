"""Rules workspace settings (#1353): `GET/PUT /admin/rule-settings/{key}`.

The RBAC matrix, the guardrails, the guardrail lists and the costing tables are one JSON document
each per tenant, replaced as a whole (`PUT`, `If-Match` = its ETag; `"0"` before the first save).
A key never saved answers the prototype's defaults with ETag "0", so the tabs are never empty.
An unknown key is a 404 like a missing resource. The body is validated by the key's contract
(`SETTING_MODELS`); a bad document is a 422 with the error paths under `doc`.

Tenant-level only for now: rows are stored with `project_id` NULL. A project override would add
rows with a project id; the table and its unique indexes already allow it.
"""

from typing import Any

from pydantic import ValidationError
from sbam_contracts.api import ErrorCode, FieldError
from sbam_contracts.rules_workspace import (
    SETTING_DEFAULTS,
    SETTING_MODELS,
    RuleSettingDoc,
    RuleSettingKey,
)
from sqlalchemy.orm import Session

from sbam_api.audit.repository import record
from sbam_api.core.auth import CurrentUser
from sbam_api.core.conflict import conflict_scope
from sbam_api.core.conventions import ApiError, etag, not_found
from sbam_api.db.repository import TenantScopedRepository
from sbam_api.masters.models import RuleSettingRow
from sbam_api.masters.service import _correlation, version_conflict


class RuleSettingRepository(TenantScopedRepository[RuleSettingRow]):
    model = RuleSettingRow

    def tenant_doc(self, key: RuleSettingKey, lock: bool = False) -> RuleSettingRow | None:
        """The tenant-level document of `key` (project_id NULL)."""
        query = self._scoped().where(
            RuleSettingRow.key == key.value, RuleSettingRow.project_id.is_(None)
        )
        if lock:  # Postgres; SQLite ignores it
            query = query.with_for_update()
        return self.session.scalars(query).one_or_none()


def setting_key(key: str) -> RuleSettingKey:
    try:
        return RuleSettingKey(key)
    except ValueError:
        raise not_found() from None


def _validated(which: RuleSettingKey, body: dict[str, Any]) -> RuleSettingDoc:
    try:
        return SETTING_MODELS[which].model_validate(body)
    except ValidationError as exc:
        raise ApiError(
            422,
            ErrorCode.VALIDATION_ERROR,
            "Invalid rule setting",
            errors=[
                FieldError(path=".".join(["doc", *(str(p) for p in e["loc"])]), message=e["msg"])
                for e in exc.errors()
            ],
        ) from None


def get_setting(session: Session, user: CurrentUser, key: str) -> tuple[RuleSettingDoc, int]:
    """(the document, its row_version); the default and 0 for a key never saved."""
    which = setting_key(key)
    row = RuleSettingRepository(session, user.context()).tenant_doc(which)
    if row is None:
        return SETTING_DEFAULTS[which], 0
    return SETTING_MODELS[which].model_validate(row.doc), row.row_version


def put_setting(
    session: Session, user: CurrentUser, key: str, body: dict[str, Any], if_match: str | None
) -> tuple[RuleSettingDoc, int]:
    out = apply_put_setting(session, user, key, body, if_match)
    session.commit()
    return out


def apply_put_setting(
    session: Session,
    user: CurrentUser,
    key: str,
    body: dict[str, Any],
    if_match: str | None,
    in_command: bool = False,
) -> tuple[RuleSettingDoc, int]:
    """The replacement and its audit row, NO commit. A concurrent first save or replace is the
    precise 409 (a savepoint under the joined command)."""
    which = setting_key(key)
    if not if_match:
        raise ApiError(
            428, ErrorCode.PRECONDITION_REQUIRED, "If-Match header required on this write"
        )
    doc = _validated(which, body)
    repo = RuleSettingRepository(session, user.context())
    row = repo.tenant_doc(which, lock=True)
    if if_match.strip().removeprefix("W/") != etag(row.row_version if row else 0):
        raise version_conflict()
    stored = doc.model_dump(mode="json")
    with conflict_scope(session, in_command, version_conflict):
        if row is None:
            row = repo.add(
                RuleSettingRow(key=which.value, doc=stored, created_by=user.keycloak_sub)
            )
        else:
            row.doc = stored
            repo.update(row, row.row_version)
        record(
            session,
            tenant_id=row.tenant_id,
            actor_id=str(user.user_id),
            action="RULE_SETTINGS_SAVED",
            entity_type="rule_setting",
            entity_id=str(row.id),
            after={"key": which.value, "row_version": row.row_version},
            correlation_id=_correlation(),
        )
    return doc, row.row_version
