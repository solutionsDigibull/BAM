"""Row-decoder fault tests, without a database or claim of SQL serialization."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sbam_api.identity.session_models import (
    CustomerAdmission,
    CustomerSessionLease,
    CustomerSessionOperation,
)
from sbam_api.identity.session_sql import decode_journal, decode_snapshot
from sbam_api.identity.session_transactions import CustomerContext, Outcome

NOW = datetime(2026, 12, 4, tzinfo=UTC)


def rows() -> tuple[CustomerAdmission, CustomerSessionLease, CustomerContext]:
    tenant, actor, admission_id = uuid4(), uuid4(), uuid4()
    admission = CustomerAdmission(
        principal_id=uuid4(),
        issuer_id=uuid4(),
        family_id=uuid4(),
        principal_security_epoch=1,
        family_generation=1,
        tenant_binding_revision=1,
        id=admission_id,
        tenant_id=tenant,
        actor_id=actor,
        issuer="https://idp.example",
        subject="subject",
        keycloak_sid="sid",
        auth_generation=1,
        latest_full_auth_at=NOW,
        revoked=False,
        terminal_reason=None,
        deny_until=NOW + timedelta(hours=12),
        deleted_at=None,
    )
    row = CustomerSessionLease(
        id=uuid4(),
        tenant_id=tenant,
        actor_id=actor,
        admission_id=admission_id,
        project_id=None,
        context_key="tenant",
        client_id="web",
        auth_generation=1,
        grant_epoch=1,
        recovery_generation=1,
        deployment_id="cell",
        initial_auth_at=NOW,
        created_at=NOW,
        last_interactive_at=NOW,
        observed_at=NOW,
        step_up_at=None,
        idle_seconds=600,
        absolute_seconds=3600,
        token_seconds=120,
        step_up_seconds=120,
        revoked=False,
        terminal_reason=None,
        row_version=1,
        deleted_at=None,
    )
    return admission, row, CustomerContext(str(actor), str(tenant))


def journal(context: CustomerContext) -> CustomerSessionOperation:
    from uuid import UUID

    return CustomerSessionOperation(
        id=uuid4(),
        tenant_id=UUID(context.tenant_id),
        actor_id=UUID(context.actor_id),
        operation_id="request",
        fingerprint="a" * 64,
        context_key="tenant",
        result_outcome="allow",
        result_reason="allowed",
        result_revision=1,
        result_expires_at=NOW + timedelta(minutes=2),
        result_idle_seconds=600,
        result_absolute_seconds=3600,
        result_token_seconds=120,
        result_step_up_seconds=120,
        deny_until=NOW + timedelta(hours=12),
        created_at=NOW,
        deleted_at=None,
    )


def test_session_sql_decodes_exact_snapshot_and_never_authorizes_journal_replay() -> None:
    admission, row, context = rows()
    state = decode_snapshot(admission, row, context)
    assert state.context == context and state.lease.binding.keycloak_sid == "sid"
    assert state.lease.binding.grant_version == 1
    history = decode_journal(journal(context), context, "request")
    assert history.result.outcome == Outcome.REPLAY and not history.result.authorizes


@pytest.mark.parametrize("field", ["tenant_id", "actor_id", "admission_id", "project_id"])
def test_session_sql_refuses_foreign_lease_binding(field: str) -> None:
    admission, row, context = rows()
    setattr(row, field, uuid4())
    with pytest.raises(ValueError, match="invalid stored session binding"):
        decode_snapshot(admission, row, context)


@pytest.mark.parametrize(
    "fault",
    [
        "context",
        "epoch",
        "naive",
        "activity_future",
        "step_up_future",
        "partial_terminal",
        "reason",
        "caps",
        "deleted",
    ],
)
def test_session_sql_refuses_corrupt_state_before_policy(fault: str) -> None:
    admission, row, context = rows()
    if fault == "context":
        row.context_key = "project:unbound"
    elif fault == "epoch":
        row.grant_epoch = 0
    elif fault == "naive":
        row.initial_auth_at = NOW.replace(tzinfo=None)
    elif fault == "activity_future":
        row.last_interactive_at = NOW + timedelta(seconds=1)
    elif fault == "step_up_future":
        row.step_up_at = NOW + timedelta(seconds=1)
    elif fault == "partial_terminal":
        row.revoked = True
    elif fault == "reason":
        row.revoked, row.terminal_reason = True, "allowed"
    elif fault == "deleted":
        admission.deleted_at = NOW
    else:
        row.absolute_seconds = 43201
    with pytest.raises(ValueError):
        decode_snapshot(admission, row, context)


@pytest.mark.parametrize(
    "field",
    [
        "principal_id",
        "issuer_id",
        "family_id",
        "principal_security_epoch",
        "family_generation",
        "tenant_binding_revision",
    ],
)
def test_session_sql_no_default_for_missing_or_invalid_central_capture(field: str) -> None:
    admission, row, context = rows()
    setattr(admission, field, None if field.endswith("_id") else 0)
    with pytest.raises(ValueError):
        decode_snapshot(admission, row, context)


@pytest.mark.parametrize("fault", ["superseded", "admission_revoked", "lease_revoked"])
def test_session_sql_retains_valid_terminal_facts_for_coordinator(fault: str) -> None:
    admission, row, context = rows()
    if fault == "superseded":
        admission.auth_generation = 2
    elif fault == "admission_revoked":
        admission.revoked, admission.terminal_reason = True, "revoked"
    else:
        row.revoked, row.terminal_reason = True, "idle_expired"
    state = decode_snapshot(admission, row, context)
    assert (
        state.admission_generation != state.lease_generation
        or state.admission_revoked
        or state.lease.revoked
    )


@pytest.mark.parametrize(
    "fault",
    [
        "tenant",
        "actor",
        "operation",
        "context",
        "fingerprint",
        "outcome_reason",
        "deny_allowed",
        "unavailable",
        "partial_caps",
        "revision",
        "retention",
        "naive",
        "deleted",
    ],
)
def test_session_sql_refuses_foreign_or_contradictory_committed_journal(fault: str) -> None:
    _, _, context = rows()
    row = journal(context)
    if fault in {"tenant", "actor"}:
        setattr(row, fault + "_id", uuid4())
    elif fault == "operation":
        row.operation_id = "other"
    elif fault == "context":
        row.context_key = "project:unbound"
    elif fault == "fingerprint":
        row.fingerprint = "not-a-digest"
    elif fault == "outcome_reason":
        row.result_reason = "revoked"
    elif fault == "deny_allowed":
        row.result_outcome = "deny"
    elif fault == "unavailable":
        row.result_outcome, row.result_reason = "unavailable", "security_state_unavailable"
    elif fault == "partial_caps":
        row.result_token_seconds = None
    elif fault == "revision":
        row.result_revision = None
    elif fault == "retention":
        row.deny_until = NOW
    elif fault == "naive":
        row.result_expires_at = NOW.replace(tzinfo=None)
    else:
        row.deleted_at = NOW
    with pytest.raises(ValueError):
        decode_journal(row, context, "request")


def test_session_sql_unknown_session_committed_denial_has_no_invented_lease_or_caps() -> None:
    _, _, context = rows()
    row = journal(context)
    row.result_outcome, row.result_reason = "deny", "unknown_session"
    row.result_revision, row.result_expires_at = None, None
    row.result_idle_seconds = row.result_absolute_seconds = None
    row.result_token_seconds = row.result_step_up_seconds = None
    result = decode_journal(row, context, "request").result
    assert result.outcome == Outcome.REPLAY and result.effective_limits is None
    assert result.reason == "unknown_session" and not result.authorizes
