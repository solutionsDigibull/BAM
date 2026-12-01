"""#1262 T12c on real PostgreSQL: concurrent acceptance of one token leaves exactly one winner.

The API-level test (tests/security/test_1262_invitation_attacks.py) runs on SQLite, which
serialises requests, so it cannot show a race. Here 20 sessions on their own connections call
`service.accept` at the same instant, so the single-winner guarantee rests on the
`UPDATE ... WHERE state = 'PENDING' RETURNING` alone: no rate limiter, no request lock.

Needs a scratch superuser DSN in `SCHEMA_CHECK_TEST_DSN` (CI's unit job has one) and skips without
it; each test gets a database of its own, migrated to head and dropped afterwards.
"""

import os
import threading
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from sbam_api.audit.models import AuditLog
from sbam_api.core.conventions import ApiError
from sbam_api.identity.models import Tenant, User
from sbam_api.invitations import service, tokens
from sbam_api.invitations.models import Invitation
from sbam_contracts.identity import UserStatus
from sbam_contracts.invitations import InvitationAccept, InvitationState
from sqlalchemy import func, select
from test_419_llm_inflight_postgres import Db

DSN = os.environ.get("SCHEMA_CHECK_TEST_DSN")
pytestmark = pytest.mark.skipif(
    DSN is None, reason="SCHEMA_CHECK_TEST_DSN names no scratch PostgreSQL"
)
ADDRESS = "race@example.com"
CONTENDERS = 20


@pytest.fixture
def db() -> Iterator[Db]:
    assert DSN is not None
    database = Db(DSN)
    yield database
    database.close()


def seed(db: Db, token: str, *, expires_in: timedelta = timedelta(days=7)) -> uuid.UUID:
    tenant, invitation = uuid.uuid4(), uuid.uuid4()
    with db.sessions() as s:
        s.add(Tenant(id=tenant, name="Race Tenant"))
        s.flush()
        s.add(
            User(
                id=uuid.uuid4(),
                tenant_id=tenant,
                keycloak_sub=str(uuid.uuid4()),
                email=ADDRESS,
                portal_roles=[],
                status=UserStatus.INVITED.value,
            )
        )
        s.add(
            Invitation(
                id=invitation,
                tenant_id=tenant,
                email=ADDRESS,
                roles=["sbam-fde"],
                state=InvitationState.PENDING.value,
                token_hash=tokens.hash_token(token),
                expires_at=datetime.now(UTC) + expires_in,
                created_by="SYSTEM",
            )
        )
        s.commit()
    return invitation


def race(db: Db, token: str) -> list[int]:
    """`CONTENDERS` accepts released together, each on its own session and connection."""
    barrier = threading.Barrier(CONTENDERS)
    results: list[int] = []
    lock = threading.Lock()

    def contender() -> None:
        barrier.wait()
        with db.sessions() as session:
            try:
                service.accept(session, InvitationAccept(token=token))
                outcome = 200
            except ApiError as exc:
                outcome = exc.status
        with lock:
            results.append(outcome)

    threads = [threading.Thread(target=contender) for _ in range(CONTENDERS)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    return results


def test_1262_t12c_pg_exactly_one_of_twenty_simultaneous_accepts_wins(db: Db) -> None:
    token = tokens.new_token()
    invitation = seed(db, token)

    results = race(db, token)

    assert sorted(results) == [200] + [404] * (CONTENDERS - 1), results
    with db.sessions() as s:
        row = s.get(Invitation, invitation)
        assert row is not None and row.state == InvitationState.ACCEPTED
        active = s.scalar(select(func.count(User.id)).where(User.status == UserStatus.ACTIVE.value))
        accepted = s.scalar(
            select(func.count(AuditLog.id)).where(AuditLog.action == "INVITATION_ACCEPTED")
        )
    assert active == 1 and accepted == 1  # one membership, one audit row


def test_1262_t12c_pg_an_expired_token_loses_every_race_and_is_marked_expired(db: Db) -> None:
    token = tokens.new_token()
    invitation = seed(db, token, expires_in=timedelta(seconds=-1))

    results = race(db, token)

    assert results == [404] * CONTENDERS
    with db.sessions() as s:
        row = s.get(Invitation, invitation)
        assert row is not None and row.state == InvitationState.EXPIRED
        active = s.scalar(select(func.count(User.id)).where(User.status == UserStatus.ACTIVE.value))
        expired = s.scalar(
            select(func.count(AuditLog.id)).where(AuditLog.action == "INVITATION_EXPIRED")
        )
    assert active == 0 and expired == 1  # nobody activated; flipped and audited once, not 20 times
