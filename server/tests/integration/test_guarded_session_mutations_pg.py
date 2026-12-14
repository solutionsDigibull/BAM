"""Actual PG lease/journal atomicity; synthetic authority, not production auth acceptance.

Reuses the explicitly owned bootstrap fixture. No live/default URL. Minimal parents and
fixture probe privileges are not canonical migrations or approved production permissions.
"""

import threading
import time
from collections.abc import Iterator
from datetime import timedelta
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from sbam_api.identity.repositories.session import GuardedSessionReader
from sbam_api.identity.repositories.session_mutations import (
    GuardedSessionMutations,
    SessionMutationUnavailableError,
)
from sbam_api.identity.session_models import CustomerSessionLease, CustomerSessionOperation
from sbam_api.identity.session_policy import Binding, SessionRole, defaults
from sbam_api.identity.session_transactions import (
    Coordinator,
    CurrentAuthority,
    CustomerContext,
    Journal,
    Outcome,
    RecoveryPermit,
    Request,
    SessionSnapshot,
)
from sqlalchemy import Column, Engine, Table, UniqueConstraint, Uuid, insert, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import test_central_identity_security_pg as central_fixture
from .test_central_identity_security_pg import (
    NOW,
    _admission,
)
from .test_central_identity_security_pg import (
    _stack_up as _stack_up,
)
from .test_central_identity_security_pg import (
    records as records,
)

_base_database = central_fixture.database

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def database(
    _base_database: tuple[Engine, Engine, dict[str, Table]],
) -> tuple[Engine, Engine, dict[str, Table]]:
    owner, probe, tables = _base_database
    metadata = tables["customer_session_admissions"].metadata
    Table(
        "projects",
        metadata,
        Column("id", Uuid, primary_key=True),
        Column("tenant_id", Uuid, nullable=False),
        UniqueConstraint("tenant_id", "id"),
    )
    metadata.tables["sbam.projects"].create(owner)
    for model in (CustomerSessionLease, CustomerSessionOperation):
        table = cast(Table, model.__table__).to_metadata(metadata)
        table.create(owner)
        tables[table.name] = table
    with probe.connect() as connection:
        role = connection.scalar(text("SELECT session_user"))
    assert isinstance(role, str) and role.startswith("central_probe_")
    from sbam_api.db.auth_lease_sql import LEASE_SIGNATURE, lease_ddl

    with owner.begin() as connection:
        # Reads and row locks only (row_version/idle_seconds UPDATE lets THIS
        # synthetic fixture simulate a concurrent writer; the production COMMAND
        # grant is updated_at only); every lease/journal WRITE goes through the
        # reviewed routine. The
        # tenant helper is a SYNTHETIC stub (the real one derives it from the fixed
        # LOGIN): it returns the tenant of the most recently enrolled admission,
        # which is the test's single live tenant.
        connection.execute(
            text(
                f"GRANT SELECT, UPDATE (updated_at, row_version, idle_seconds) ON "
                f'sbam.customer_session_leases TO "{role}"'
            )
        )
        connection.execute(text(f'GRANT SELECT ON sbam.customer_session_operations TO "{role}"'))
        connection.execute(text("CREATE SCHEMA IF NOT EXISTS bam_auth"))
        connection.execute(
            text(
                "CREATE OR REPLACE FUNCTION bam_auth.caller_tenant_v1() RETURNS uuid LANGUAGE sql "
                "STABLE AS $$ SELECT tenant_id FROM sbam.customer_session_admissions "
                "ORDER BY ctid DESC LIMIT 1 $$"
            )
        )
        for statement in lease_ddl():
            kept = "\n".join(
                line
                for line in statement.split("\n")
                if not line.startswith(("ALTER FUNCTION", "REVOKE ALL"))
            )
            connection.exec_driver_sql(kept, execution_options={"no_parameters": True})
        connection.execute(text(f'GRANT USAGE ON SCHEMA bam_auth TO "{role}"'))
        connection.execute(text(f'GRANT EXECUTE ON FUNCTION {LEASE_SIGNATURE} TO "{role}"'))
    return owner, probe, tables


class FixtureGuard:
    """Synthetic authority fixture ONLY; proves no production current authority."""

    def __init__(self, session: Session, context: CustomerContext) -> None:
        self.session, self.context = session, context
        self.root = session.get_transaction()

    def assert_held(self, session: Session, context: CustomerContext) -> None:
        assert session is self.session and context == self.context
        assert session.get_transaction() is self.root and session.in_transaction()

    def assert_admission(self, session: Session, context: CustomerContext, admission: Any) -> None:
        self.assert_held(session, context)
        assert admission.actor_id == UUID(context.actor_id)
        assert admission.tenant_id == UUID(context.tenant_id)


@pytest.fixture
def enrolled(
    database: tuple[Engine, Engine, dict[str, Table]], records: dict[str, Any]
) -> tuple[CustomerContext, Binding, dict[str, Any]]:
    owner, _, tables = database
    admission = _admission(records)
    lease_id = uuid4()
    with owner.begin() as connection:
        connection.execute(insert(tables["customer_session_admissions"]), admission)
        connection.execute(
            insert(tables["customer_session_leases"]),
            {
                "id": lease_id,
                "tenant_id": records["tenant"],
                "actor_id": records["user"],
                "admission_id": admission["id"],
                "project_id": None,
                "context_key": "tenant",
                "client_id": "web",
                "auth_generation": 1,
                "grant_epoch": 1,
                "recovery_generation": 1,
                "deployment_id": "deployment",
                "initial_auth_at": NOW,
                "last_interactive_at": NOW,
                "observed_at": NOW,
                "idle_seconds": 1800,
                "absolute_seconds": 43200,
                "token_seconds": 300,
                "step_up_seconds": 300,
                "revoked": False,
                "created_at": NOW,
                "updated_at": NOW,
                "row_version": 1,
            },
        )
    context = CustomerContext(str(records["user"]), str(records["tenant"]))
    binding = Binding(
        admission["issuer"], "subject", "sid", str(lease_id), "web", context.tenant_id, 1
    )
    return context, binding, {**records, "lease": lease_id}


@pytest.fixture
def loaded(
    database: tuple[Engine, Engine, dict[str, Table]],
    enrolled: tuple[CustomerContext, Binding, dict[str, Any]],
) -> Iterator[tuple[Session, GuardedSessionReader, SessionSnapshot, Journal]]:
    _, probe, _ = database
    context, binding, _ = enrolled
    session = Session(probe, expire_on_commit=False)
    session.info["tenant_id"] = UUID(context.tenant_id)
    session.connection()
    reader = GuardedSessionReader(session, context, FixtureGuard(session, context))
    original = reader.load(binding)
    assert original is not None
    _, result = _decision(original)
    try:
        yield session, reader, original, Journal(context, "a" * 64, result)
    finally:
        reader.close()
        session.rollback()
        session.close()


def _decision(original: SessionSnapshot) -> tuple[SessionSnapshot, Any]:
    changed, result = Coordinator._decide(
        Request("request", original.context, original.lease.binding),
        original,
        CurrentAuthority(original.context, original.lease.binding, (defaults(SessionRole.FDE),)),
        RecoveryPermit(original.context, "deployment", 1, NOW + timedelta(seconds=60)),
        NOW + timedelta(seconds=1),
    )
    assert changed is not None
    return changed, result


def _observed(owner: Engine, values: dict[str, Any]) -> tuple[int, int]:
    with owner.connect() as connection:
        version = connection.scalar(
            text("SELECT row_version FROM sbam.customer_session_leases WHERE id=:lease"), values
        )
        count = connection.scalar(
            text("SELECT count(*) FROM sbam.customer_session_operations WHERE tenant_id=:tenant"),
            values,
        )
        assert isinstance(version, int) and isinstance(count, int)
        return version, count


def _apply(loaded: tuple[Session, GuardedSessionReader, SessionSnapshot, Journal]) -> None:
    session, reader, original, journal = loaded
    changed, _ = _decision(original)
    GuardedSessionMutations(session, original.context, reader).apply(
        original, changed, journal, retain_until=NOW + timedelta(days=1)
    )


def test_guarded_pg_lease_and_journal_commit_together(
    database: tuple[Engine, Engine, dict[str, Table]],
    enrolled: tuple[CustomerContext, Binding, dict[str, Any]],
    loaded: tuple[Session, GuardedSessionReader, SessionSnapshot, Journal],
) -> None:
    _apply(loaded)
    loaded[0].commit()
    assert _observed(database[0], enrolled[2]) == (2, 1)


def test_guarded_pg_owner_rollback_removes_both_writes(
    database: tuple[Engine, Engine, dict[str, Table]],
    enrolled: tuple[CustomerContext, Binding, dict[str, Any]],
    loaded: tuple[Session, GuardedSessionReader, SessionSnapshot, Journal],
) -> None:
    _apply(loaded)
    loaded[0].rollback()
    assert _observed(database[0], enrolled[2]) == (1, 0)


@pytest.mark.parametrize("failure_call", [2, 3])
def test_guarded_pg_postwrite_guard_failure_rolls_back_all(
    database: tuple[Engine, Engine, dict[str, Table]],
    enrolled: tuple[CustomerContext, Binding, dict[str, Any]],
    loaded: tuple[Session, GuardedSessionReader, SessionSnapshot, Journal],
    monkeypatch: pytest.MonkeyPatch,
    failure_call: int,
) -> None:
    original_assert = loaded[1].assert_loaded
    calls = 0

    def interrupted(*args: Any) -> None:
        nonlocal calls
        calls += 1
        original_assert(*args)
        if calls == failure_call:
            raise RuntimeError("synthetic postwait fence refusal")

    monkeypatch.setattr(loaded[1], "assert_loaded", interrupted)
    with pytest.raises(RuntimeError, match="postwait fence refusal"):
        _apply(loaded)
    loaded[0].rollback()
    assert _observed(database[0], enrolled[2]) == (1, 0)


def test_guarded_pg_duplicate_journal_rolls_back_lease_update(
    database: tuple[Engine, Engine, dict[str, Table]],
    enrolled: tuple[CustomerContext, Binding, dict[str, Any]],
    loaded: tuple[Session, GuardedSessionReader, SessionSnapshot, Journal],
) -> None:
    owner, _, tables = database
    original, journal = loaded[2], loaded[3]
    result = journal.result
    with owner.begin() as connection:
        connection.execute(
            insert(tables["customer_session_operations"]),
            {
                "tenant_id": UUID(original.context.tenant_id),
                "actor_id": UUID(original.context.actor_id),
                "operation_id": result.operation_id,
                "fingerprint": journal.fingerprint,
                "context_key": "tenant",
                "result_outcome": "allow",
                "result_reason": "allowed",
                "result_revision": 2,
                "result_expires_at": result.expires_at,
                "result_idle_seconds": 1800,
                "result_absolute_seconds": 43200,
                "result_token_seconds": 300,
                "result_step_up_seconds": 300,
                "deny_until": NOW + timedelta(days=1),
                "created_at": NOW,
                "updated_at": NOW,
                "row_version": 1,
            },
        )
    with pytest.raises(IntegrityError):
        _apply(loaded)
    loaded[0].rollback()
    assert _observed(owner, enrolled[2]) == (1, 1)


def test_guarded_pg_stale_revision_refuses_before_journal(
    database: tuple[Engine, Engine, dict[str, Table]],
    enrolled: tuple[CustomerContext, Binding, dict[str, Any]],
    loaded: tuple[Session, GuardedSessionReader, SessionSnapshot, Journal],
) -> None:
    loaded[0].execute(
        text("UPDATE sbam.customer_session_leases SET row_version=2 WHERE id=:lease"), enrolled[2]
    )
    with pytest.raises(SessionMutationUnavailableError, match="revision unavailable"):
        _apply(loaded)
    loaded[0].rollback()
    assert _observed(database[0], enrolled[2]) == (1, 0)


def test_guarded_pg_old_root_handle_cannot_write_after_commit(
    database: tuple[Engine, Engine, dict[str, Table]],
    enrolled: tuple[CustomerContext, Binding, dict[str, Any]],
    loaded: tuple[Session, GuardedSessionReader, SessionSnapshot, Journal],
) -> None:
    loaded[0].commit()
    with pytest.raises(ValueError, match="transaction unavailable"):
        _apply(loaded)
    assert _observed(database[0], enrolled[2]) == (1, 0)


def test_guarded_pg_committed_journal_decodes_only_as_nonauthorizing_replay(
    database: tuple[Engine, Engine, dict[str, Table]],
    enrolled: tuple[CustomerContext, Binding, dict[str, Any]],
    loaded: tuple[Session, GuardedSessionReader, SessionSnapshot, Journal],
) -> None:
    _apply(loaded)
    loaded[0].commit()
    with Session(database[1]) as session:
        session.info["tenant_id"] = UUID(enrolled[0].tenant_id)
        session.connection()
        reader = GuardedSessionReader(session, enrolled[0], FixtureGuard(session, enrolled[0]))
        journal = reader.lookup("request")
        assert journal is not None and journal.result.outcome == Outcome.REPLAY
        assert journal.result.authorizes is False


class JoinedFixtureAuthority(FixtureGuard):
    """Transaction identity fixture, not a real tenant/central grant adapter."""

    def __init__(self, session: Session, context: CustomerContext, binding: Binding) -> None:
        super().__init__(session, context)
        self.binding = binding

    def current(self) -> CurrentAuthority:
        self.assert_held(self.session, self.context)
        return CurrentAuthority(self.context, self.binding, (defaults(SessionRole.FDE),))


@pytest.fixture(scope="module")
def joined_effects(database: tuple[Engine, Engine, dict[str, Table]]) -> Table:
    from sqlalchemy import String

    owner, probe, tables = database
    effects = Table(
        "joined_command_fixture",
        tables["users"].metadata,
        Column("id", Uuid, primary_key=True),
        Column("tenant_id", Uuid, nullable=False),
        Column("kind", String(20), nullable=False),
    )
    effects.create(owner)
    with probe.connect() as connection:
        role = connection.scalar(text("SELECT session_user"))
    assert isinstance(role, str) and role.startswith("central_probe_")
    with owner.begin() as connection:
        connection.execute(text(f'GRANT SELECT, INSERT ON sbam.joined_command_fixture TO "{role}"'))
    return effects


def _joined(
    loaded: tuple[Session, GuardedSessionReader, SessionSnapshot, Journal],
    effects: Table,
    *,
    now: list[Any],
    fail_audit: bool = False,
) -> Any:
    from sbam_api.identity.joined_commands import JoinedCustomerCommand
    from sbam_api.identity.repositories.customer_authority import CustomerAuthorityGuard

    session, reader, original, _ = loaded

    def audit(current: Session, request: Request, result: Any) -> None:
        current.execute(
            insert(effects).values(
                id=uuid4(), tenant_id=UUID(request.context.tenant_id), kind="audit"
            )
        )
        if fail_audit:
            raise RuntimeError("synthetic audit refusal")

    return JoinedCustomerCommand(
        session,
        cast(
            CustomerAuthorityGuard,
            JoinedFixtureAuthority(session, original.context, original.lease.binding),
        ),
        reader,
        RecoveryPermit(original.context, "deployment", 1, NOW + timedelta(seconds=30)),
        clock=lambda: now[0],
        audit=audit,
    )


def _effects(owner: Engine, effects: Table, tenant: str) -> list[str]:
    from sqlalchemy import select

    with owner.connect() as connection:
        return sorted(
            connection.scalars(select(effects.c.kind).where(effects.c.tenant_id == UUID(tenant)))
        )


def test_joined_pg_domain_audit_outbox_lease_journal_commit_together(
    database: tuple[Engine, Engine, dict[str, Table]],
    enrolled: tuple[CustomerContext, Binding, dict[str, Any]],
    loaded: tuple[Session, GuardedSessionReader, SessionSnapshot, Journal],
    joined_effects: Table,
) -> None:
    now = [NOW + timedelta(seconds=1)]

    def body(session: Session) -> str:
        for kind in ("business", "outbox"):
            session.execute(
                insert(joined_effects).values(
                    id=uuid4(), tenant_id=UUID(enrolled[0].tenant_id), kind=kind
                )
            )
        return "fixture-result"

    receipt = _joined(loaded, joined_effects, now=now).execute(
        Request("request", enrolled[0], enrolled[1]),
        body,
        retain_until=NOW + timedelta(days=1),
        command_digest="b" * 64,
    )
    assert receipt.security.outcome == Outcome.ALLOW and receipt.value == "fixture-result"
    assert _observed(database[0], enrolled[2]) == (2, 1)
    assert _effects(database[0], joined_effects, enrolled[0].tenant_id) == [
        "audit",
        "business",
        "outbox",
    ]


def test_joined_pg_late_expiry_rolls_back_domain_outbox_but_commits_denial(
    database: tuple[Engine, Engine, dict[str, Table]],
    enrolled: tuple[CustomerContext, Binding, dict[str, Any]],
    loaded: tuple[Session, GuardedSessionReader, SessionSnapshot, Journal],
    joined_effects: Table,
) -> None:
    session, reader, _, journal = loaded
    session.execute(
        text("UPDATE sbam.customer_session_leases SET idle_seconds=10 WHERE id=:lease"), enrolled[2]
    )
    original = reader.load(enrolled[1])
    assert original is not None
    current = (session, reader, original, journal)
    now = [NOW + timedelta(seconds=1)]

    def body(current: Session) -> str:
        for kind in ("business", "outbox"):
            current.execute(
                insert(joined_effects).values(
                    id=uuid4(), tenant_id=UUID(enrolled[0].tenant_id), kind=kind
                )
            )
        now[0] = NOW + timedelta(seconds=11)
        return "hidden"

    receipt = _joined(current, joined_effects, now=now).execute(
        Request("request", enrolled[0], enrolled[1]),
        body,
        retain_until=NOW + timedelta(days=1),
        command_digest="b" * 64,
    )
    assert receipt.security.outcome == Outcome.DENY and receipt.security.reason == "idle_expired"
    assert receipt.value is None and _observed(database[0], enrolled[2]) == (2, 1)
    assert _effects(database[0], joined_effects, enrolled[0].tenant_id) == ["audit"]


def test_joined_pg_audit_failure_rolls_back_business_and_security(
    database: tuple[Engine, Engine, dict[str, Table]],
    enrolled: tuple[CustomerContext, Binding, dict[str, Any]],
    loaded: tuple[Session, GuardedSessionReader, SessionSnapshot, Journal],
    joined_effects: Table,
) -> None:
    now = [NOW + timedelta(seconds=1)]

    def body(session: Session) -> None:
        session.execute(
            insert(joined_effects).values(
                id=uuid4(), tenant_id=UUID(enrolled[0].tenant_id), kind="business"
            )
        )

    receipt = _joined(loaded, joined_effects, now=now, fail_audit=True).execute(
        Request("request", enrolled[0], enrolled[1]),
        body,
        retain_until=NOW + timedelta(days=1),
        command_digest="b" * 64,
    )
    assert receipt.security.outcome == Outcome.UNAVAILABLE
    assert _observed(database[0], enrolled[2]) == (1, 0)
    assert _effects(database[0], joined_effects, enrolled[0].tenant_id) == []


def test_joined_pg_replay_does_not_repeat_committed_effects(
    database: tuple[Engine, Engine, dict[str, Table]],
    enrolled: tuple[CustomerContext, Binding, dict[str, Any]],
    loaded: tuple[Session, GuardedSessionReader, SessionSnapshot, Journal],
    joined_effects: Table,
) -> None:
    now = [NOW + timedelta(seconds=1)]
    calls = 0

    def body(session: Session) -> None:
        nonlocal calls
        calls += 1
        session.execute(
            insert(joined_effects).values(
                id=uuid4(), tenant_id=UUID(enrolled[0].tenant_id), kind="business"
            )
        )

    request = Request("request", enrolled[0], enrolled[1])
    first = _joined(loaded, joined_effects, now=now).execute(
        request, body, retain_until=NOW + timedelta(days=1), command_digest="b" * 64
    )
    assert first.security.outcome == Outcome.ALLOW
    with Session(database[1], expire_on_commit=False) as session:
        session.info["tenant_id"] = UUID(enrolled[0].tenant_id)
        session.connection()
        reader = GuardedSessionReader(session, enrolled[0], FixtureGuard(session, enrolled[0]))
        second = _joined((session, reader, loaded[2], loaded[3]), joined_effects, now=now).execute(
            request, body, retain_until=NOW + timedelta(days=1), command_digest="b" * 64
        )
        assert second.security.outcome == Outcome.REPLAY and second.value is None
    assert calls == 1 and _effects(database[0], joined_effects, enrolled[0].tenant_id) == [
        "audit",
        "business",
    ]


def test_joined_pg_callback_session_commit_is_refused_before_publication(
    database: tuple[Engine, Engine, dict[str, Table]],
    enrolled: tuple[CustomerContext, Binding, dict[str, Any]],
    loaded: tuple[Session, GuardedSessionReader, SessionSnapshot, Journal],
    joined_effects: Table,
) -> None:
    from sbam_api.identity.session_transactions import Commit

    now = [NOW + timedelta(seconds=1)]

    def wrong(session: Session) -> None:
        session.execute(
            insert(joined_effects).values(
                id=uuid4(), tenant_id=UUID(enrolled[0].tenant_id), kind="business"
            )
        )
        session.commit()

    receipt = _joined(loaded, joined_effects, now=now).execute(
        Request("request", enrolled[0], enrolled[1]),
        wrong,
        retain_until=NOW + timedelta(days=1),
        command_digest="b" * 64,
    )
    assert (
        receipt.security.outcome == Outcome.UNAVAILABLE and receipt.security.committed == Commit.NO
    )
    assert _observed(database[0], enrolled[2]) == (1, 0)
    assert _effects(database[0], joined_effects, enrolled[0].tenant_id) == []


def test_joined_pg_concurrent_revocation_wins_the_race_denies_and_commits_no_business(
    database: tuple[Engine, Engine, dict[str, Any]],
    enrolled: tuple[CustomerContext, Binding, dict[str, Any]],
    joined_effects: Table,
) -> None:
    """Two real PostgreSQL connections: a concurrent revocation that holds the
    admission row makes the joined command (a restricted probe LOGIN) WAIT at
    `reader.load` FOR UPDATE, and once the
    revocation commits the command denies (`admission_revoked`) and commits no
    business/outbox — only
    the denial journal and its audit. This is the joined-path equivalent of the write-guard
    revoke-first race, through the actual lease/admission tables."""
    from sbam_api.identity.joined_commands import JoinedCustomerCommand
    from sbam_api.identity.repositories.customer_authority import CustomerAuthorityGuard

    owner, probe, _ = database
    context, binding, records = enrolled
    # Connection B: a revocation of the admission, holding its row lock (NOT yet committed).
    revoker = owner.connect()
    revoker.execute(
        text(
            "UPDATE sbam.customer_session_admissions SET revoked=true,"
            "terminal_reason='admission_revoked',"
            "row_version=row_version+1 WHERE id=(SELECT admission_id FROM "
            "sbam.customer_session_leases "
            "WHERE id=:lease)"
        ),
        {"lease": records["lease"]},
    )
    out: dict[str, Any] = {}

    def run() -> None:
        session = Session(probe, expire_on_commit=False)
        session.info["tenant_id"] = UUID(context.tenant_id)
        session.connection()
        reader = GuardedSessionReader(session, context, FixtureGuard(session, context))
        now = [NOW + timedelta(seconds=1)]

        def body(current: Session) -> str:
            for kind in ("business", "outbox"):
                current.execute(
                    insert(joined_effects).values(
                        id=uuid4(), tenant_id=UUID(context.tenant_id), kind=kind
                    )
                )
            return "must-not-persist"

        def audit(current: Session, request: Request, result: Any) -> None:
            current.execute(
                insert(joined_effects).values(
                    id=uuid4(), tenant_id=UUID(context.tenant_id), kind="audit"
                )
            )

        command = JoinedCustomerCommand(
            session,
            cast(CustomerAuthorityGuard, JoinedFixtureAuthority(session, context, binding)),
            reader,
            RecoveryPermit(context, "deployment", 1, NOW + timedelta(seconds=30)),
            clock=lambda: now[0],
            audit=audit,
        )
        try:
            receipt = command.execute(
                Request("race", context, binding),
                body,
                retain_until=NOW + timedelta(days=1),
                command_digest="c" * 64,
            )
            out["outcome"] = receipt.security.outcome
            out["reason"] = receipt.security.reason
            out["value"] = receipt.value
        except Exception as exc:  # pragma: no cover - surfaced via the assertion below
            out["exc"] = repr(exc)
        finally:
            session.rollback()
            reader.close()
            session.close()

    thread = threading.Thread(target=run)
    thread.start()
    time.sleep(0.6)
    assert thread.is_alive(), "the joined command must block on the revoked admission row"
    revoker.commit()  # the revocation lands; the command unblocks and re-reads it
    revoker.close()
    thread.join(5)
    assert out.get("outcome") == Outcome.DENY, out
    assert out.get("reason") == "admission_revoked" and out.get("value") is None
    # business and outbox never persisted; only the denial's audit row is present
    assert _effects(owner, joined_effects, context.tenant_id) == ["audit"]
