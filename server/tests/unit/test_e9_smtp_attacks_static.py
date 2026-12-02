"""E-SMTP.9 (#1268) adversarial tests that need no service code: contracts, models, migration.

Each test is one attack from the chaos matrix (docs/security/chaos-findings.md). A test that
documents a CONFIRMED gap is `xfail(strict=True)` with its finding id, so the suite stays green
and flips loudly (XPASS = fail) the moment the gap is fixed; then the marker is removed.
"""

import re
from pathlib import Path
from typing import cast

import pytest
from pydantic import ValidationError
from sbam_api.email.models import EmailOutbox
from sbam_api.invitations.models import Invitation
from sbam_contracts.email_outbox import EmailMessage
from sbam_contracts.invitations import InvitationAccept, InvitationCreate
from sqlalchemy import String, Table

INVITATIONS = cast(Table, Invitation.__table__)
OUTBOX = cast(Table, EmailOutbox.__table__)
MIGRATION = next(
    (Path(__file__).parents[2] / "api/sbam_api/migrations/versions").glob(
        "*_email_outbox_invitations.py"
    )
).read_text()

BASE = {
    "kind": "INVITATION",
    "to": "a@example.test",
    "subject": "Welcome",
    "template": "invitation",
    "idempotency_key": "k1",
}


def _msg(**over: str) -> EmailMessage:
    return EmailMessage.model_validate({**BASE, **over})


# --- T10: header injection through message inputs ---

INJECTIONS = ["Hi\r\nBcc: evil@x.test", "Hi\nX-Evil: 1", "Hi\u2028X-Evil: 1", "Hi\rX-Evil: 1"]


@pytest.mark.parametrize(
    "to",
    [
        "a@example.test\r\nBcc: e@x.test",
        "a@example.test,b@example.test",
        "a@example.test>\r\nBcc:x",
        '"a b"@example.test',
    ],
)
def test_e9_t10_recipient_header_injection_is_refused(to: str) -> None:
    with pytest.raises(ValidationError):
        _msg(to=to)


@pytest.mark.xfail(strict=True, reason="F-001: EmailMessage.subject accepts CR/LF/U+2028")
@pytest.mark.parametrize("subject", INJECTIONS)
def test_e9_t10_subject_with_line_break_is_refused(subject: str) -> None:
    with pytest.raises(ValidationError):
        _msg(subject=subject)


@pytest.mark.xfail(
    strict=True, reason="F-002: EmailMessage.template accepts paths and control characters"
)
@pytest.mark.parametrize(
    "template", ["../../etc/passwd", "invitation\r\nX: 1", "/abs/path", "a/../b"]
)
def test_e9_t10_template_name_is_a_plain_name(template: str) -> None:
    with pytest.raises(ValidationError):
        _msg(template=template)


# --- T12: one live invite per (tenant, normalized email) ---


@pytest.mark.parametrize("raw", ["A@Example.TEST", "  a@example.test  ", "a@EXAMPLE.test\t"])
def test_e9_t12_address_variants_normalize_to_one_address(raw: str) -> None:
    canonical = InvitationCreate(email="a@example.test", roles=["sbam-fde"]).email
    assert InvitationCreate(email=raw, roles=["sbam-fde"]).email == canonical


@pytest.mark.parametrize(
    "raw", ["ä@example.test", "a@exämple.test", "a\u200b@example.test", "\uff21@example.test"]
)
def test_e9_t12_unicode_lookalikes_are_refused_not_folded(raw: str) -> None:
    with pytest.raises(ValidationError):
        InvitationCreate(email=raw, roles=["sbam-fde"])


def test_e9_t12_the_database_enforces_one_live_invite_per_address() -> None:
    idx = {str(i.name): i for i in INVITATIONS.indexes}
    unique = idx["uq_invitations_tenant_id_email_pending"]
    assert unique.unique
    assert [c.name for c in unique.columns] == ["tenant_id", "email"]
    for dialect in ("postgresql", "sqlite"):
        predicate = unique.dialect_options[dialect]["where"]
        assert predicate is not None
        assert str(predicate.compile(compile_kwargs={"literal_binds": True})) == (
            "sbam.invitations.state = 'PENDING'"
        )


# --- T06: only the hash is stored; the token is write-only ---


def test_e9_t06_invitation_table_has_no_raw_token_column() -> None:
    cols = {c.name for c in INVITATIONS.columns}
    assert "token_hash" in cols
    assert not {c for c in cols if "token" in c and c != "token_hash"}
    assert not {c for c in cols if "secret" in c or "password" in c}


def test_e9_t06_token_hash_is_unique_and_sha256_sized() -> None:
    col = INVITATIONS.c.token_hash
    assert col.unique and cast(String, col.type).length == 64


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "short",
        "a" * 31,
        "a" * 129,
        "has space" + "a" * 40,
        "a" * 40 + "\n",
        "../" + "a" * 40,
        "a" * 40 + "==",
    ],
)
def test_e9_t06_accept_refuses_malformed_tokens_before_any_lookup(bad: str) -> None:
    with pytest.raises(ValidationError):
        InvitationAccept(token=bad)


def test_e9_t06_accept_refuses_a_non_string_token() -> None:
    with pytest.raises(ValidationError):
        InvitationAccept(token=b"a" * 43)  # type: ignore[arg-type]


# --- T21b: the outbox idempotency key is a DATABASE unique constraint ---


def test_e9_t21b_idempotency_key_is_unique_per_tenant_in_the_model() -> None:
    idx = {str(i.name): i for i in OUTBOX.indexes}
    uq = idx["uq_email_outbox_tenant_id_idempotency_key"]
    assert uq.unique and [c.name for c in uq.columns] == ["tenant_id", "idempotency_key"]


def test_e9_t21b_idempotency_key_is_unique_per_tenant_in_the_migration() -> None:
    pattern = (
        r'"uq_email_outbox_tenant_id_idempotency_key",\s*"email_outbox",'
        r'\s*\["tenant_id", "idempotency_key"\],\s*unique=True'
    )
    assert re.search(pattern, MIGRATION)
