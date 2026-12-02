"""Synthetic, non-secret identity persistence fixtures shared by schema/repository tests."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sbam_api.identity.approval_models import AccountApproval
from sbam_api.identity.provisioning_models import ProvisioningOperation

NOW = datetime.now(UTC)
TENANT = uuid4()
ACTOR = uuid4()


def approval(tenant: object = TENANT, **over: object) -> AccountApproval:
    values = dict(
        tenant_id=tenant,
        actor_id=ACTOR,
        actor_sub="actor",
        session_id="session",
        approval_email="operator@example.test",
        code_digest="a" * 64,
        key_version=1,
        expires_at=NOW + timedelta(minutes=5),
        idempotency_key=str(uuid4()),
        request_fingerprint="b" * 64,
        request_snapshot=dict(
            purpose="CREATE",
            target_email="target@example.test",
            target_role="sbam-admin" if tenant is not None else "super-admin",
            tenant_id=str(tenant) if tenant else None,
        ),
    )
    values.update(over)
    return AccountApproval(**values)


def operation(**over: object) -> ProvisioningOperation:
    values = dict(
        tenant_id=TENANT,
        source_kind="INVITATION",
        source_id=uuid4(),
        ownership_marker=uuid4(),
        state="PENDING",
        request_snapshot=dict(email="target@example.test", roles=["sbam-fde"]),
    )
    values.update(over)
    return ProvisioningOperation(**values)
