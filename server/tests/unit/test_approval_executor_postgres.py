# ruff: noqa: S106, S608, E501, RUF100, F811, F401
"""The approval executor end to end as a real tenant JOB login (routing ON): a confirmed approval is released by discovery
only after the target's own mailbox proof (CREATE) or at once (PROMOTE), then driven to a committed, replay-safe outcome
by the reviewed routines. The approval row is the single source of truth; a crash at any checkpoint never grants twice.
"""

import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sbam_api.identity.approval_invitation import invitation_id_for
from sbam_api.identity.invitation_discovery import discover_approvals
from sbam_api.identity.invitation_provisioning import step
from sbam_api.identity.provisioning_mirror_repository import RoutineMirror
from test_approval_mirror_postgres import Ap
from test_central_authority_postgres import A, World, w
from test_provisioning_job_postgres import Provider, Rig
from test_provisioning_mirror_postgres import jw

pytest_plugins = ("test_project_tenant_root_postgres",)


class ARig(Rig):
    """The FDE rig's job login, provider and session factory; the operation comes from a confirmed approval."""

    def __init__(self, w: World, purpose: str) -> None:
        super().__init__(w)
        self.ap = Ap(w, purpose)
        # the approval's operation starts AWAITING_ACCEPTANCE with no lease, exactly as `confirm` leaves it
        self.ap.set(
            "UPDATE sbam.identity_provisioning_operations SET state='AWAITING_ACCEPTANCE',checkpoint='AWAITING_ACCEPTANCE',attempts=0,lease_owner=NULL,lease_until=NULL,lease_fence=0 WHERE id=%s",
            self.ap.id,
        )
        self.purpose = purpose
        self.provider.subject = str(self.ap.id)

    def op(self) -> uuid.UUID:
        return self.ap.id

    def release(self) -> int:
        return discover_approvals(self.sessions, self.ctx)

    def state(self) -> str:
        return str(
            self.row(
                "SELECT state FROM sbam.identity_provisioning_operations WHERE id=%s", self.ap.id
            )[0]
        )

    def holder(self) -> Any:
        who = self.ap.target if self.purpose == "PROMOTE" else self.ap.id
        return self.row(
            "SELECT status, portal_roles, idp_sync_pending_at IS NOT NULL FROM sbam.users WHERE id=%s",
            who,
        )


@pytest.fixture
def create(jw: World) -> Iterator[ARig]:
    r = ARig(jw, "CREATE")
    yield r
    r.engine.dispose()


@pytest.fixture
def promote(jw: World) -> Iterator[ARig]:
    r = ARig(jw, "PROMOTE")
    yield r
    r.engine.dispose()


def test_ax01_create_waits_for_the_targets_own_acceptance_then_commits_once(create: ARig) -> None:
    assert (
        create.release() == 0 and create.state() == "AWAITING_ACCEPTANCE"
    )  # not accepted: not executed
    assert create.run() == "NO_WORK" and create.holder() is None
    create.ap.accept_invitation()
    assert create.release() == 1 and create.release() == 0
    assert [create.run() for _ in range(3)] == ["PREPARED", "ACTIVE", "COMPLETE"]
    assert create.holder() == ("ACTIVE", ["sbam-admin"], False)
    assert create.run() == "COMPLETE" and create.holder() == (
        "ACTIVE",
        ["sbam-admin"],
        False,
    )  # replay


def test_ax02_promote_is_released_at_once_and_adds_the_one_role(promote: ARig) -> None:
    assert promote.release() == 1
    assert [promote.run() for _ in range(3)] == ["PREPARED", "ACTIVE", "COMPLETE"]
    status, roles, pending = promote.holder()
    assert (
        status == "ACTIVE" and sorted(roles) == ["sbam-admin", "sbam-fde"] and pending is True
    )  # role reaches the IdP via sync
    assert promote.run() == "COMPLETE" and sorted(promote.holder()[1]) == ["sbam-admin", "sbam-fde"]


def test_ax03_a_crash_after_the_write_before_the_checkpoint_never_grants_twice(
    promote: ARig,
) -> None:
    promote.release()
    assert promote.run() == "PREPARED"
    ap = promote.ap
    # a worker holds the lease, makes the grant, then dies before it can checkpoint
    ap.set(
        "UPDATE sbam.identity_provisioning_operations SET lease_owner=%s,lease_fence=1,lease_until=now()+interval '2 minutes' WHERE id=%s",
        ap.owner,
        ap.id,
    )
    assert ap.call("PROMOTE") == "PROMOTED"
    ap.set(
        "UPDATE sbam.identity_provisioning_operations SET lease_until=now()-interval '1 second' WHERE id=%s",
        ap.id,
    )
    assert ap.roles(ap.target).count("sbam-admin") == 1
    # the next worker reclaims, replays the same grant (a no-op) and finishes
    assert promote.run(timedelta(minutes=10)) == "ACTIVE"
    assert promote.run(timedelta(minutes=10)) == "COMPLETE"
    assert ap.roles(ap.target).count("sbam-admin") == 1 and sorted(ap.roles(ap.target)) == [
        "sbam-admin",
        "sbam-fde",
    ]


def test_ax04_a_demoted_initiator_blocks_the_grant_at_any_checkpoint(promote: ARig) -> None:
    promote.release()
    assert promote.run() == "PREPARED"
    promote.ap.set(
        "UPDATE sbam.users SET portal_roles=ARRAY['sbam-fde'] WHERE id=%s", promote.ap.admin
    )
    assert promote.run() == "REFUSED"
    assert "sbam-admin" not in promote.holder()[1] and promote.state() == "FAILED"


def test_ax05_a_demoted_initiator_after_acceptance_creates_no_admin(create: ARig) -> None:
    create.ap.accept_invitation()
    create.release()
    create.ap.set(
        "UPDATE sbam.users SET portal_roles=ARRAY['sbam-fde'] WHERE id=%s", create.ap.admin
    )
    assert create.run() == "REFUSED" and create.holder() is None and create.state() == "FAILED"


def test_ax06_accepting_the_invitation_alone_provisions_nothing(create: ARig) -> None:
    create.ap.accept_invitation()
    assert create.holder() is None  # acceptance proves the mailbox and grants nothing
    assert create.state() == "AWAITING_ACCEPTANCE"


def test_ax07_end_to_end_create_confirm_invitation_accept_discovery_executor(
    create: ARig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The whole CREATE path with the real invitation code: the target's own invitation is issued, its token is accepted
    through the real `accept`, discovery releases the operation, the executor drives it to COMPLETE as the JOB login.
    """
    from sbam_api.identity.approval_invitation import create_target_invitation
    from sbam_api.invitations import tokens
    from sbam_api.invitations.config import InvitationConfig
    from sbam_api.invitations.service import accept
    from sbam_contracts.invitations import InvitationAccept
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import NullPool

    ap = create.ap
    issued: list[str] = []
    real = tokens.new_token

    def capture() -> str:
        token = real()
        issued.append(token)
        return token

    monkeypatch.setattr(tokens, "new_token", capture)
    owner = sessionmaker(
        create_engine(
            ap.w.db.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
        ),
        expire_on_commit=False,
    )
    with owner() as s:
        assert create_target_invitation(
            s,
            create.ctx,
            approval_id=ap.approval,
            initiator_id=ap.admin,
            initiator_sub=str(ap.admin),
            target_email=ap.email,
            config=InvitationConfig(),
        )
        s.commit()
    assert len(issued) == 1 and create.release() == 0 and create.state() == "AWAITING_ACCEPTANCE"
    with owner() as s:
        accept(s, InvitationAccept(token=issued[0]))
    assert create.holder() is None  # accepted: the mailbox is proven, nothing is provisioned
    assert create.release() == 1
    assert [create.run() for _ in range(3)] == ["PREPARED", "ACTIVE", "COMPLETE"]
    assert create.holder() == ("ACTIVE", ["sbam-admin"], False)
    with owner() as s:  # a second use of the token is the one 404, and nothing changes
        from sbam_api.core.conventions import ApiError

        with pytest.raises(ApiError):
            accept(s, InvitationAccept(token=issued[0]))
    assert create.holder() == ("ACTIVE", ["sbam-admin"], False)
