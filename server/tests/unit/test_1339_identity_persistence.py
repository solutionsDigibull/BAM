"""MODEL-T03/T04: scoped repositories and bounded fenced execution (#1339)."""

from collections.abc import Iterator
from datetime import timedelta
from typing import cast
from uuid import uuid4

import pytest
from identity_persistence import ACTOR, NOW, TENANT, approval, operation
from sbam_api.core.conventions import ApiError
from sbam_api.db.base import Base
from sbam_api.db.operator_scope import operator_scope as platform_scope
from sbam_api.db.repository import TenantContext
from sbam_api.identity.approval_models import AccountApproval
from sbam_api.identity.approval_repository import ApprovalRepository, InternalOperatorContext
from sbam_api.identity.provisioning_models import ProvisioningOperation
from sbam_api.identity.provisioning_repository import ProvisioningRepository
from sqlalchemy import Table, create_engine
from sqlalchemy.orm import Session


@pytest.fixture
def session() -> Iterator[Session]:
    engine = create_engine("sqlite://", execution_options={"schema_translate_map": {"sbam": None}})
    Base.metadata.create_all(
        engine,
        tables=[
            cast(Table, AccountApproval.__table__),
            cast(Table, ProvisioningOperation.__table__),
        ],
    )
    with Session(engine, expire_on_commit=False) as s:
        yield s
    engine.dispose()


def test_model_t03_wrong_tenant_and_wrong_actor_are_invisible(session: Session) -> None:
    row = ApprovalRepository(session, TenantContext(TENANT)).add(approval())
    other = ApprovalRepository(session, TenantContext(uuid4()))
    assert other.get(row.id) is None
    assert other.locked(row.id, ACTOR, "session") is None
    assert (
        ApprovalRepository(session, TenantContext(TENANT)).locked(row.id, uuid4(), "session")
        is None
    )


def test_model_t03_operator_scope_is_explicit_and_rechecked(session: Session) -> None:
    context = InternalOperatorContext(ACTOR, "session")
    with pytest.raises(PermissionError):
        ApprovalRepository(session, context)
    with platform_scope(session, "MODEL-T03 synthetic internal operator"):
        repo = ApprovalRepository(session, context)
        row = repo.add(approval(None))
        assert repo.get(row.id) is row
        tenant = ApprovalRepository(session, TenantContext(TENANT)).add(approval())
        assert repo.get(tenant.id) is None
    with pytest.raises(PermissionError):
        repo.get(row.id)
    assert ApprovalRepository(session, TenantContext(TENANT)).get(row.id) is None


def test_model_t04_fence_expiry_and_checkpoints(session: Session) -> None:
    repo = ProvisioningRepository(session, TenantContext(TENANT))
    row = repo.add(operation())
    session.commit()
    owner = uuid4()
    claim = repo.claim(NOW, owner, timedelta(seconds=10))
    assert claim is row and row.lease_fence == 1
    session.commit()
    assert repo.claim(NOW, uuid4(), timedelta(seconds=10)) is None
    assert not repo.checkpoint(
        row.id,
        owner=owner,
        fence=1,
        now=NOW + timedelta(seconds=10),
        state="PREPARED",
        subject="subject",
    )
    next_owner = uuid4()
    assert repo.claim(NOW + timedelta(seconds=10), next_owner, timedelta(seconds=10)) is row
    assert row.lease_fence == 2
    assert not repo.checkpoint(
        row.id,
        owner=owner,
        fence=1,
        now=NOW + timedelta(seconds=11),
        state="PREPARED",
        subject="subject",
    )
    assert repo.checkpoint(
        row.id,
        owner=next_owner,
        fence=2,
        now=NOW + timedelta(seconds=11),
        state="PREPARED",
        subject="subject",
    )
    session.commit()
    assert row.idp_subject == "subject" and row.lease_owner is None


def test_model_t04_retry_preserves_checkpoint_and_bounds_attempts(session: Session) -> None:
    repo = ProvisioningRepository(session, TenantContext(TENANT))
    row = repo.add(operation(state="PREPARED", idp_subject="owned", attempts=9))
    session.commit()
    owner = uuid4()
    assert repo.claim(NOW, owner, timedelta(seconds=30)) is row
    assert row.attempts == 10
    assert repo.retry(
        row.id,
        owner=owner,
        fence=row.lease_fence,
        now=NOW,
        delay=timedelta(seconds=10),
        error_code="IDP_UNAVAILABLE",
    )
    session.commit()
    assert row.state == "FAILED" and row.idp_subject == "owned"
    assert repo.claim(NOW + timedelta(days=1), uuid4(), timedelta(seconds=10)) is None


@pytest.mark.parametrize("state", ["AWAITING_ACCEPTANCE", "COMPLETE", "FAILED"])
def test_model_t04_only_runnable_checkpoints_are_claimed(session: Session, state: str) -> None:
    repo = ProvisioningRepository(session, TenantContext(TENANT))
    repo.add(
        operation(
            state=state,
            checkpoint="PENDING" if state == "FAILED" else state,
            idp_subject="owned" if state == "COMPLETE" else None,
        )
    )
    session.commit()
    assert repo.claim(NOW, uuid4(), timedelta(seconds=10)) is None


def test_model_t04_expired_owner_cannot_schedule_retry(session: Session) -> None:
    repo = ProvisioningRepository(session, TenantContext(TENANT))
    row = repo.add(operation())
    owner = uuid4()
    repo.claim(NOW, owner, timedelta(seconds=10))
    session.commit()
    assert not repo.retry(
        row.id,
        owner=owner,
        fence=1,
        now=NOW + timedelta(seconds=10),
        delay=timedelta(seconds=10),
        error_code="IDP_UNAVAILABLE",
    )


def test_model_t03_operator_intents_are_also_actor_session_bound(session: Session) -> None:
    with platform_scope(session, "MODEL-T03 synthetic operator binding"):
        repo = ApprovalRepository(session, InternalOperatorContext(ACTOR, "session"))
        row = repo.add(approval(None))
        assert (
            ApprovalRepository(session, InternalOperatorContext(uuid4(), "session")).get(row.id)
            is None
        )
        assert (
            ApprovalRepository(session, InternalOperatorContext(ACTOR, "other-session")).get(row.id)
            is None
        )
        with pytest.raises(ApiError) as error:
            repo.add(approval(None, actor_id=uuid4()))
        assert error.value.status == 404


def test_model_t04_repository_claim_never_commits(session: Session) -> None:
    repo = ProvisioningRepository(session, TenantContext(TENANT))
    row = repo.add(operation())
    session.commit()
    identifier = row.id
    assert repo.claim(NOW, uuid4(), timedelta(seconds=10)) is row
    session.rollback()
    restored = repo.get(identifier)
    assert restored is not None
    assert (restored.attempts, restored.lease_fence, restored.lease_owner) == (0, 0, None)


@pytest.mark.parametrize("lease", [timedelta(0), timedelta(seconds=-1), timedelta(minutes=6)])
def test_model_t04_unbounded_or_nonpositive_lease_refused(
    session: Session, lease: timedelta
) -> None:
    with pytest.raises(ValueError):
        ProvisioningRepository(session, TenantContext(TENANT)).claim(NOW, uuid4(), lease)


def test_model_t04_failed_retry_preserves_last_provider_checkpoint(session: Session) -> None:
    repo = ProvisioningRepository(session, TenantContext(TENANT))
    row = repo.add(operation(state="ACTIVE", idp_subject="owned", attempts=9))
    session.commit()
    owner = uuid4()
    repo.claim(NOW, owner, timedelta(seconds=30))
    assert repo.retry(
        row.id,
        owner=owner,
        fence=row.lease_fence,
        now=NOW,
        delay=timedelta(seconds=10),
        error_code="DELIVERY_UNAVAILABLE",
    )
    session.commit()
    assert (row.state, row.checkpoint, row.idp_subject) == ("FAILED", "ACTIVE", "owned")


def test_model_t04_exhausted_crashed_owner_is_recorded_without_erasing_stage(
    session: Session,
) -> None:
    repo = ProvisioningRepository(session, TenantContext(TENANT))
    row = repo.add(operation(state="PREPARED", idp_subject="owned", attempts=9))
    session.commit()
    repo.claim(NOW, uuid4(), timedelta(seconds=10))
    assert repo.fail_exhausted(NOW) == []
    assert repo.fail_exhausted(NOW + timedelta(seconds=10)) == [row.id]
    session.commit()
    assert (row.state, row.checkpoint, row.last_error_code) == (
        "FAILED",
        "PREPARED",
        "RETRY_EXHAUSTED",
    )


def test_model_t04_successful_stage_advance_resets_only_stage_attempt_budget(
    session: Session,
) -> None:
    repo = ProvisioningRepository(session, TenantContext(TENANT))
    row = repo.add(operation(attempts=9))
    session.commit()
    owner = uuid4()
    repo.claim(NOW, owner, timedelta(seconds=10))
    assert repo.checkpoint(row.id, owner=owner, fence=1, now=NOW, state="PREPARED", subject="owned")
    assert (row.attempts, row.lease_fence, row.checkpoint) == (0, 1, "PREPARED")
    assert repo.claim(NOW, owner, timedelta(seconds=10)) is row
    assert (row.attempts, row.lease_fence) == (1, 2)


@pytest.mark.parametrize(
    "values",
    [
        {"state": "FAILED", "checkpoint": "PENDING", "idp_subject": "owned"},
        {"state": "ACTIVE", "checkpoint": "PREPARED", "idp_subject": "owned"},
        {"state": "FAILED", "checkpoint": "FAILED"},
    ],
)
def test_model_t02_database_rejects_inconsistent_retained_checkpoint(
    session: Session, values: dict[str, object]
) -> None:
    from sqlalchemy.exc import IntegrityError

    session.add(operation(**values))
    with pytest.raises(IntegrityError):
        session.flush()


@pytest.mark.parametrize(
    "other", [InternalOperatorContext(ACTOR, "other"), InternalOperatorContext(uuid4(), "session")]
)
def test_model_t03_cross_operator_update_is_404_without_incidental_flush(
    session: Session,
    other: InternalOperatorContext,
) -> None:
    with platform_scope(session, "MODEL-T03 borrowed operator entity"):
        owner = ApprovalRepository(session, other)
        row = owner.add(approval(None, actor_id=other.actor_id, session_id=other.session_id))
        session.commit()
        identifier, version = row.id, row.row_version
        session.expire(row, ["actor_id", "session_id"])
        row.attempts = 1
        mine = ApprovalRepository(session, InternalOperatorContext(ACTOR, "session"))
        with pytest.raises(ApiError) as error:
            mine.update(row, version)
        assert error.value.status == 404
        session.commit()
        original = owner.get(identifier)
        assert original is not None and original.attempts == 0


@pytest.mark.parametrize(
    "source_context,target_context",
    [
        (TenantContext(TENANT), InternalOperatorContext(ACTOR, "session")),
        (InternalOperatorContext(ACTOR, "session"), TenantContext(TENANT)),
        (TenantContext(uuid4()), TenantContext(TENANT)),
    ],
)
def test_model_t03_cross_scope_borrowed_update_does_not_flush_after_refusal(
    session: Session,
    source_context: TenantContext | InternalOperatorContext,
    target_context: TenantContext | InternalOperatorContext,
) -> None:
    tenant = source_context.tenant_id if isinstance(source_context, TenantContext) else None
    with platform_scope(session, "MODEL-T03 borrowed cross-scope entity"):
        source = ApprovalRepository(session, source_context)
        row = source.add(approval(tenant))
        session.commit()
        identifier, version = row.id, row.row_version
        row.attempts = 1
        with pytest.raises(ApiError) as error:
            ApprovalRepository(session, target_context).update(row, version)
        assert error.value.status == 404
        session.commit()
        original = source.get(identifier)
        assert original is not None and original.attempts == 0


@pytest.mark.parametrize(
    "source_context,target_context",
    [
        (TenantContext(TENANT), InternalOperatorContext(ACTOR, "session")),
        (InternalOperatorContext(ACTOR, "session"), TenantContext(TENANT)),
        (TenantContext(uuid4()), TenantContext(TENANT)),
    ],
)
@pytest.mark.parametrize("method", ["add", "update", "soft_delete"])
def test_model_t03_provisioning_borrowed_update_is_404_and_commit_cannot_flush_it(
    session: Session,
    source_context: TenantContext | InternalOperatorContext,
    target_context: TenantContext | InternalOperatorContext,
    method: str,
) -> None:
    tenant = source_context.tenant_id if isinstance(source_context, TenantContext) else None
    row = operation(tenant_id=tenant)
    if tenant is None:
        row.source_kind = "APPROVAL"
        row.request_snapshot = {
            "purpose": "CREATE",
            "target_email": "target@example.test",
            "target_role": "super-admin",
            "tenant_id": None,
        }
    with platform_scope(session, "MODEL-T03 borrowed provisioning entity"):
        source = ProvisioningRepository(session, source_context)
        source.add(row)
        session.commit()
        identifier, version = row.id, row.row_version
        session.expire(row, ["tenant_id"])
        row.attempts = 1
        with pytest.raises(ApiError) as error:
            target = ProvisioningRepository(session, target_context)
            if method == "update":
                target.update(row, version)
            elif method == "add":
                target.add(row)
            else:
                target.soft_delete(row)
        assert error.value.status == 404
        session.commit()
        original = source.get(identifier)
        assert original is not None and original.attempts == 0
