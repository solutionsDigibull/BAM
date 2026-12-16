"""UI status endpoints: provisioning-operation status (concealed 404, owner-or-admin) and SMTP
status
(no secret ever)."""

import uuid
from pathlib import Path
from typing import cast

import pytest
from fastapi import FastAPI
from sbam_api.db.repository import TenantContext
from sbam_api.identity.provisioning_models import ProvisioningOperation
from sbam_api.identity.provisioning_repository import ProvisioningRepository
from test_auth import ADMIN_A, TENANT_A
from test_projects import ADMIN
from test_rbac import FDE, Harness

SECRET = "s3cret-password-value"  # noqa: S105 - a synthetic test value


@pytest.fixture
def h(tmp_path: Path) -> Harness:
    return Harness(tmp_path)


def _op(h: Harness, tenant: uuid.UUID, created_by: str, email: str = "x@acme.com") -> uuid.UUID:

    ProvisioningOperation.__table__.create(h.sessions().get_bind(), checkfirst=True)  # type: ignore[attr-defined]
    with h.sessions() as s:
        op = ProvisioningRepository(s, TenantContext(tenant)).add(
            ProvisioningOperation(
                tenant_id=tenant,
                source_kind="INVITATION",
                source_id=uuid.uuid4(),
                request_snapshot={"email": email, "roles": ["sbam-fde"]},
                ownership_marker=uuid.uuid4(),
                state="PENDING",
                checkpoint="PENDING",
                created_by=created_by,
            )
        )
        s.commit()
        return op.id


def test_ps_01_the_tenant_admin_reads_status_and_a_fabricated_id_is_the_same_404(
    h: Harness,
) -> None:
    op = _op(h, TENANT_A, str(uuid.uuid4()))
    ok = h.call("GET", f"/admin/provisioning-operations/{op}", h.admin_a())
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert (
        body["checkpoint"] == "PENDING"
        and body["subject_email"] == "x@acme.com"
        and body["source_kind"] == "INVITATION"
    )
    assert set(body) == {
        "operation_id",
        "source_kind",
        "checkpoint",
        "subject_email",
        "created_at",
        "updated_at",
        "fence",
    }
    missing = h.call("GET", f"/admin/provisioning-operations/{uuid.uuid4()}", h.admin_a())
    assert missing.status_code == 404 and missing.json()["code"] == "NOT_FOUND"


def test_ps_02_another_tenants_admin_gets_the_identical_concealed_404(h: Harness) -> None:
    op = _op(h, TENANT_A, str(ADMIN_A))
    other = h.call("GET", f"/admin/provisioning-operations/{op}", h.admin_b())
    missing = h.call("GET", f"/admin/provisioning-operations/{uuid.uuid4()}", h.admin_b())
    assert other.status_code == missing.status_code == 404
    assert (
        other.json()["code"] == missing.json()["code"]
        and other.json()["title"] == missing.json()["title"]
    )
    assert "x@acme.com" not in other.text


def test_ps_03_smtp_status_reports_worker_flags_and_never_a_secret(
    h: Harness, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from datetime import UTC, datetime

    from sbam_api.email.smtp_status import publish
    from sbam_contracts.mail_status import MailConfigurationSnapshot

    root = h.realm.token(tenant_id=None, realm_access={"roles": ["super-admin"]})
    path = tmp_path / "mail-status.json"
    monkeypatch.setenv("SBAM_SMTP_STATUS_PATH", str(path))
    # Incidental API environment settings must never override the worker's validated snapshot.
    for name, value in {
        "SBAM_SMTP_HOST": "mail.internal.example",
        "SBAM_SMTP_FROM": "noreply@example.test",
        "SBAM_SMTP_USER": "mailer-user",
        "SBAM_SMTP_PASSWORD": SECRET,
    }.items():
        monkeypatch.setenv(name, value)
    publish(
        path,
        MailConfigurationSnapshot(
            host_set=False, from_set=False, configured=False, observed_at=datetime.now(UTC)
        ),
    )
    off = h.call("GET", "/admin/smtp/status", root)
    assert off.status_code == 200
    assert off.json()["configured"] is False and off.json()["host_set"] is False
    for name in (
        "SBAM_SMTP_HOST",
        "SBAM_SMTP_FROM",
        "SBAM_SMTP_USER",
        "SBAM_SMTP_PASSWORD",
        "SBAM_SMTP_RELAY",
    ):
        monkeypatch.delenv(name, raising=False)
    publish(
        path,
        MailConfigurationSnapshot(
            host_set=True, from_set=True, configured=True, observed_at=datetime.now(UTC)
        ),
    )
    on = h.call("GET", "/admin/smtp/status", root)
    assert (
        on.status_code == 200 and on.json()["configured"] is True and on.json()["from_set"] is True
    )
    for leaked in (SECRET, "mailer-user", "mail.internal.example", "noreply@example.test"):
        assert leaked not in on.text
    assert set(on.json()) == {"configured", "host_set", "from_set", "last_send"}
    assert h.call("GET", "/admin/smtp/status", h.admin_a()).status_code == 403


def test_ps_04_no_projection_is_unavailable_even_with_api_smtp_environment(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SBAM_SMTP_STATUS_PATH", raising=False)
    monkeypatch.setenv("SBAM_SMTP_HOST", "mail.internal.example")
    monkeypatch.setenv("SBAM_SMTP_FROM", "noreply@example.test")
    monkeypatch.setenv("SBAM_SMTP_USER", "mailer-user")
    monkeypatch.setenv("SBAM_SMTP_PASSWORD", SECRET)
    root = h.realm.token(tenant_id=None, realm_access={"roles": ["super-admin"]})
    response = h.call("GET", "/admin/smtp/status", root)
    assert response.status_code == 503
    assert response.json()["code"] == "SERVICE_UNAVAILABLE"
    assert SECRET not in response.text


def test_features_lists_disabled_operations_for_any_signed_in_user(h: Harness) -> None:
    cast(FastAPI, h.client.app).state.disabled_features = frozenset({"export", "build"})
    for token in (h.admin_a(), h.fde_a1()):
        r = h.call("GET", "/features", token)
        assert r.status_code == 200 and r.json() == {"disabled": ["build", "export"]}
        assert r.headers["cache-control"] == "no-store"
    assert h.client.get("/api/v1/features").status_code == 401
