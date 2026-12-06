"""SQL-backed read admission on an existing credential-verified root; no HTTP wiring.

The mandatory local assertions are infrastructure supplied by the HTTP owner, not
request booleans. They must never fetch credentials, contact an IdP or acquire locks.
A staged ALLOW can guard reads ONLY on this exact root. It is not a later business
capability, does not commit, and must not be used for a mutating handler.
"""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser
from sbam_api.identity.assurance import require_assurance
from sbam_api.identity.repositories.central import CentralCapture
from sbam_api.identity.session_policy import Activity, Binding, SessionRole
from sbam_api.identity.session_transactions import (
    COMMITTED_DENIAL_REASONS,
    CustomerContext,
    Operation,
    RecoveryPermit,
    Request,
)

_ERROR = "SQL read admission unavailable"
_FAILED = "auth_sql_read_stage_failed"
_QUERY = text(
    "SELECT outcome,reason,lease_revision,expires_at,backend_pid,transaction_id::text,"
    "valid_until FROM bam_auth.admit_session_v1("
    ":tenant,:credential_generation,:login,:oid,:database,:issuer,:principal,:family,"
    ":issuer_uri,:subject,:sid,:principal_epoch,:family_generation,:permit_until,"
    ":actor,:project,:lease,:client,:binding_revision,:grant_epoch,:deployment,"
    ":recovery_generation,:required_role,:verified_roles,:operation,:audit,:retain_until,"
    ":source_until,:assurance)"
)


class SqlReadAdmissionUnavailableError(RuntimeError):
    """Fixed refusal; owning caller must rollback and discard a failed Session."""


def _aware(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise SqlReadAdmissionUnavailableError(_ERROR)
    return value.astimezone(UTC)


class SqlReadAdmissionStage:
    """Owns no transaction: keeps a nontransferable proof of staged read admission."""

    def __init__(
        self,
        session: Session,
        *,
        request: Request,
        user: CurrentUser,
        capture: CentralCapture,
        permit: RecoveryPermit,
        tenant_binding_revision: int,
        required_role: SessionRole,
        source_until: datetime,
        audit_id: UUID,
        retain_until: datetime,
        credential_receipt: Callable[[Session, CustomerContext], Any],
        assert_verified_ingress: Callable[[CurrentUser, Binding, datetime], None],
        clock: Callable[[], datetime],
    ) -> None:
        self._session, self._context, self._request = session, request.context, request
        self._permit, self._clock, self._credential = permit, clock, credential_receipt
        self._root = session.get_transaction()
        self._connection: Connection | None = None
        self._connection_root: Any = None
        self._driver: Any = None
        self._receipt: Any = None
        self._last: datetime | None = None
        self._valid_until = _aware(source_until)
        self._closed = False
        self._outcome = "unavailable"
        self._reason = "security_state_unavailable"
        self._expiry: datetime | None = None
        failed = False
        try:
            context, binding = request.context, request.binding
            if (
                request.operation != Operation.EVALUATE
                or request.activity != Activity.BACKGROUND
                or binding.tenant_id != context.tenant_id
                or permit.context != context
                or user.user_id != UUID(context.actor_id)
                or user.tenant_id != UUID(context.tenant_id)
                or user.keycloak_sub != binding.subject
                or user.session_id != binding.keycloak_sid
                or user.client_id != binding.client_id
                or type(user.auth_time) is not int
                or user.auth_time <= 0
                or required_role not in (SessionRole.FDE, SessionRole.ADMIN)
                or required_role.value not in user.roles
                or type(tenant_binding_revision) is not int
                or tenant_binding_revision < 1
                or not isinstance(audit_id, UUID)
                or not audit_id.int
                or self._root is None
                or session.in_nested_transaction()
            ):
                raise SqlReadAdmissionUnavailableError(_ERROR)
            # This verifies local token/proof provenance before any SQL is acquired here.
            assert_verified_ingress(user, binding, source_until)
            require_assurance(
                user,
                minimum=2 if required_role is SessionRole.ADMIN else 1,
                max_age=None,
                now=clock(),
            )
            self._structural(initial=True)
            receipt = credential_receipt(session, context)
            self._receipt = receipt
            pool = receipt.binding
            if str(pool.tenant_id) != context.tenant_id or pool.purpose.value != "command":
                raise SqlReadAdmissionUnavailableError(_ERROR)
            self._connection = session.connection()
            self._connection_root = self._connection.get_transaction()
            self._driver = self._connection.connection.dbapi_connection
            self._assert_root(initial=True)
            self._valid_until = min(
                _aware(source_until),
                _aware(permit.valid_until),
                _aware(receipt.binding_valid_until),
            )
            parameters = {
                "tenant": pool.tenant_id,
                "credential_generation": pool.credential_generation,
                "login": pool.login,
                "oid": receipt.role_oid,
                "database": pool.database,
                "issuer": capture.issuer_id,
                "principal": capture.principal_id,
                "family": capture.family_id,
                "issuer_uri": binding.issuer,
                "subject": binding.subject,
                "sid": binding.keycloak_sid,
                "principal_epoch": capture.principal_epoch,
                "family_generation": capture.family_generation,
                "permit_until": permit.valid_until,
                "actor": UUID(context.actor_id),
                "project": UUID(context.project_id) if context.project_id else None,
                "lease": UUID(binding.lease_id),
                "client": binding.client_id,
                "binding_revision": tenant_binding_revision,
                "grant_epoch": binding.grant_version,
                "deployment": permit.deployment_id,
                "recovery_generation": permit.generation,
                "required_role": required_role.value,
                "verified_roles": sorted(user.roles),
                "operation": UUID(request.operation_id),
                "audit": audit_id,
                "retain_until": _aware(retain_until),
                "source_until": _aware(source_until),
                "assurance": 2 if required_role is SessionRole.ADMIN else 1,
            }
            with session.no_autoflush:
                row = session.execute(_QUERY, parameters).one()
            self._assert_root()
            if (
                row[0] not in {"allow", "deny", "replay"}
                or row[4] != receipt.backend_pid
                or str(row[5]) != receipt.transaction_id
                or _aware(row[6]) > self._valid_until
                or (
                    row[0] == "allow"
                    and (
                        row[1] != "allowed"
                        or row[3] is None
                        or type(row[2]) is not int
                        or row[2] < 1
                    )
                )
                or (row[0] == "deny" and row[1] not in COMMITTED_DENIAL_REASONS)
                or (row[0] == "replay" and row[1] not in COMMITTED_DENIAL_REASONS | {"allowed"})
            ):
                raise SqlReadAdmissionUnavailableError(_ERROR)
            self._outcome, self._reason = str(row[0]), str(row[1])
            self._expiry = _aware(row[3]) if row[3] is not None else None
            self._valid_until = min(self._valid_until, _aware(row[6]))
            self._time()
        except Exception:
            failed = True
        except BaseException:
            session.info[_FAILED] = True
            raise
        if failed:
            session.info[_FAILED] = True
            # Outside the except block: private SQL/driver text is not retained as context.
            raise SqlReadAdmissionUnavailableError(_ERROR)

    def _structural(self, *, initial: bool = False) -> None:
        s = self._session
        if (
            self._closed
            or s.info.get(_FAILED)
            or self._root is None
            or s.get_transaction() is not self._root
            or not s.in_transaction()
            or not s.is_active
            or s.new
            or s.dirty
            or s.deleted
            or (initial and s.in_nested_transaction())
        ):
            raise SqlReadAdmissionUnavailableError(_ERROR)

    def _time(self) -> None:
        now = _aware(self._clock())
        if (
            (self._last is not None and now < self._last)
            or now >= self._valid_until
            or not timedelta(0) < _aware(self._permit.valid_until) - now <= timedelta(seconds=60)
        ):
            raise SqlReadAdmissionUnavailableError(_ERROR)
        self._last = now

    def _assert_root(self, *, initial: bool = False) -> None:
        self._structural(initial=initial)
        c = self._connection
        if (
            c is None
            or c.closed
            or not c.in_transaction()
            or c.get_transaction() is not self._connection_root
            or c.connection.dbapi_connection is not self._driver
            or getattr(getattr(self._driver, "info", None), "backend_pid", None)
            != self._receipt.backend_pid
        ):
            raise SqlReadAdmissionUnavailableError(_ERROR)
        current = self._credential(self._session, self._context)
        if current != self._receipt:
            raise SqlReadAdmissionUnavailableError(_ERROR)
        # Detect raw SQL COMMIT/BEGIN which leaves SQLAlchemy's root objects unchanged.
        pid, xid = c.execute(
            text("SELECT pg_catalog.pg_backend_pid()," "pg_catalog.pg_current_xact_id()::text")
        ).one()
        if pid != self._receipt.backend_pid or str(xid) != self._receipt.transaction_id:
            raise SqlReadAdmissionUnavailableError(_ERROR)
        self._time()

    @property
    def outcome(self) -> str:
        return self._outcome

    @property
    def reason(self) -> str:
        return self._reason

    def assert_read_held(self, session: Session, context: CustomerContext) -> None:
        """Before/after protected reads and before owning commit; never after commit."""
        failed = False
        try:
            if session is not self._session or context != self._context or self._outcome != "allow":
                raise SqlReadAdmissionUnavailableError(_ERROR)
            self._assert_root()
            self._time()
            if self._expiry is None or self._last is None or self._last >= self._expiry:
                raise SqlReadAdmissionUnavailableError(_ERROR)
        except Exception:
            failed = True
        except BaseException:
            self._session.info[_FAILED] = True
            raise
        if failed:
            self._session.info[_FAILED] = True
            raise SqlReadAdmissionUnavailableError(_ERROR)

    def close(self) -> None:
        """Invalidates this handle; caller still owns rollback, commit and socket cleanup."""
        self._closed = True
