"""ADR 0049 steps a-c: the super-admin allow-list, checked on every request, and the audit of every
refusal. SQLite stands in for Postgres, so nothing here needs Docker. That the runtime role can only
read the table is a Postgres privilege: it is covered by the migration, not by these tests.

`GET /admin/smtp/status` is the demonstrative route throughout: a plain GET with no body and no
side effect, so a test can focus on the gate itself. It's one of the 2 routes `super_admin()`
actually guards today (the other, `POST /admin/filetypes/import`, needs a multipart file and is
exercised on its own in `test_filetypes_import.py`); the gate runs identically before either."""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from grants_fake import GrantOnly
from sbam_api.core.auth import NoSuperAdmins
from sbam_api.email.smtp_status import publish
from sbam_api.super_admin import repository
from sbam_api.super_admin.grants import SqlSuperAdminGrants
from sbam_api.super_admin.models import SuperAdminGrant
from sbam_contracts.mail_status import MailConfigurationSnapshot
from test_auth import ADMIN_A, problem
from test_identity import ROOT, Harness

SMTP_STATUS = "/admin/smtp/status"


@pytest.fixture
def h(tmp_path: Path) -> Iterator[Harness]:
    yield Harness(tmp_path)


def use_grants(h: Harness, grants: object) -> None:
    h.client.app.state.auth.super_admins = grants  # type: ignore[attr-defined]


def give_smtp_worker_evidence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The route is the gate's demonstrative probe, not an SMTP test: give it a 200-shaped
    worker projection so these tests exercise the super-admin gate, not the unrelated
    worker-evidence fail-closed path added in 87c580b9."""
    path = tmp_path / "smtp-status.json"
    monkeypatch.setenv("SBAM_SMTP_STATUS_PATH", str(path))
    publish(
        path,
        MailConfigurationSnapshot(
            host_set=True, from_set=True, configured=True, observed_at=datetime.now(UTC)
        ),
    )


def status(h: Harness, token: str | None = None) -> object:
    return h.call("GET", SMTP_STATUS, token or h.root())


def test_adr0049_t01_a_super_admin_not_on_the_list_is_refused_and_audited(h: Harness) -> None:
    use_grants(h, GrantOnly(set()))
    problem(status(h), 403, "WRONG_PORTAL")
    assert h.audit.denials == ["super_admin_not_granted"]


def test_adr0049_t02_a_super_admin_on_the_list_passes(
    h: Harness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    give_smtp_worker_evidence(tmp_path, monkeypatch)
    use_grants(h, GrantOnly({str(ROOT)}))
    assert status(h).status_code == 200  # type: ignore[attr-defined]
    assert h.audit.denials == []


def test_adr0049_t03_removing_the_grant_denies_the_next_request(
    h: Harness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    give_smtp_worker_evidence(tmp_path, monkeypatch)
    grants = GrantOnly({str(ROOT)})
    use_grants(h, grants)
    assert status(h).status_code == 200  # type: ignore[attr-defined]
    grants.remove(str(ROOT))  # the very next request, no token expiry in between
    problem(status(h), 403, "WRONG_PORTAL")
    assert h.audit.denials == ["super_admin_not_granted"]


def test_adr0049_t04_without_an_allow_list_nobody_is_a_super_admin(h: Harness) -> None:
    use_grants(h, NoSuperAdmins())  # the default of `Auth`: fail closed
    problem(status(h), 403, "WRONG_PORTAL")
    assert h.audit.denials == ["super_admin_not_granted"]


def test_adr0049_t05_a_token_without_the_role_is_refused_and_audited(h: Harness) -> None:
    use_grants(h, GrantOnly({str(ADMIN_A)}))  # on the list, but the token has no super-admin role
    admin = h.realm.token(ADMIN_A, realm_access={"roles": ["sbam-admin"]})
    problem(status(h, admin), 403, "WRONG_PORTAL")
    assert h.audit.denials == ["super_admin_role_missing"]


def test_adr0049_t06_both_refusals_look_the_same_to_the_caller(h: Harness) -> None:
    use_grants(h, GrantOnly(set()))
    not_listed = status(h).json()  # type: ignore[attr-defined]
    admin = h.realm.token(ADMIN_A, realm_access={"roles": ["sbam-admin"]})
    no_role = status(h, admin).json()  # type: ignore[attr-defined]
    assert {k: v for k, v in not_listed.items() if k != "correlation_id"} == {
        k: v for k, v in no_role.items() if k != "correlation_id"
    }  # the response never says which check failed


def test_adr0049_t07_the_sql_port_reads_the_table_on_every_call(h: Harness) -> None:
    with h.sessions() as s:
        SuperAdminGrant.metadata.create_all(
            s.get_bind(), tables=[SuperAdminGrant.metadata.tables["sbam.super_admin_grants"]]
        )
    grants = SqlSuperAdminGrants(lambda: h.sessions)
    sub = str(uuid.uuid4())
    assert grants.is_granted(sub) is False  # the table starts empty: fail closed
    with h.sessions() as s:
        s.add(SuperAdminGrant(keycloak_sub=sub, granted_by="test"))
        s.commit()
    assert grants.is_granted(sub) is True
    assert grants.is_granted(str(uuid.uuid4())) is False  # another subject is not on the list
    with h.sessions() as s:
        s.query(SuperAdminGrant).delete()
        s.commit()
    assert grants.is_granted(sub) is False  # gone on the very next call: no cache
    with h.sessions() as s:
        assert repository.is_granted(s, sub) is False


# --- the internal grant/revoke path: every change is audited, in the same transaction -----------


def audit_session(h: Harness):  # type: ignore[no-untyped-def]
    from sbam_api.audit.models import AuditLog

    with h.sessions() as s:
        SuperAdminGrant.metadata.create_all(
            s.get_bind(),
            tables=[
                SuperAdminGrant.metadata.tables["sbam.super_admin_grants"],
                AuditLog.metadata.tables["sbam.audit_log"],
            ],
        )
    return h.sessions


def test_adr0049_t08_a_grant_and_a_revoke_each_write_one_audit_row(h: Harness) -> None:
    from sbam_api.audit.models import AuditLog
    from sbam_api.super_admin import admin

    sessions = audit_session(h)
    sub = str(uuid.uuid4())
    with sessions() as s:
        assert admin.grant(s, sub, by="operator-1", note="first operator") is True
    assert SqlSuperAdminGrants(lambda: sessions).is_granted(sub) is True
    with sessions() as s:
        assert admin.revoke(s, sub, by="operator-1") is True
    assert SqlSuperAdminGrants(lambda: sessions).is_granted(sub) is False
    with sessions() as s:
        rows = list(s.query(AuditLog).order_by(AuditLog.at))
    assert [(r.action, r.entity_id, r.actor_id, r.tenant_id) for r in rows] == [
        (admin.GRANTED, sub, "operator-1", None),
        (admin.REVOKED, sub, "operator-1", None),
    ]


def test_adr0049_t09_repeating_a_grant_or_a_revoke_changes_and_audits_nothing(h: Harness) -> None:
    from sbam_api.audit.models import AuditLog
    from sbam_api.super_admin import admin

    sessions = audit_session(h)
    sub = str(uuid.uuid4())
    with sessions() as s:
        assert admin.revoke(s, sub, by="op") is False  # nothing to revoke
        assert admin.grant(s, sub, by="op") is True
        assert admin.grant(s, sub, by="op") is False  # already there
    with sessions() as s:
        assert s.query(AuditLog).count() == 1  # only the one real grant


def test_adr0049_t10_the_command_refuses_a_subject_that_is_not_a_uuid() -> None:
    from sbam_api.super_admin import admin

    with pytest.raises(SystemExit):
        admin.main(["grant", "not-a-uuid", "--by", "op"])
