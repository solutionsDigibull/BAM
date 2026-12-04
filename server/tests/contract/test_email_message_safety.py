"""MAIL-SAFE: validate internal email shape before enqueue/dispatch (#1391)."""

import pytest
from pydantic import ValidationError
from sbam_contracts.email_outbox import EmailMessage


def message(**changes: str) -> EmailMessage:
    return EmailMessage.model_validate(
        {
            "kind": "INVITATION",
            "to": "recipient@example.test",
            "subject": "Welcome",
            "template": "invitation",
            "idempotency_key": "synthetic-key",
            **changes,
        }
    )


@pytest.mark.parametrize(
    "control",
    [chr(x) for x in range(32)] + [chr(x) for x in range(127, 160)] + ["\u2028", "\u2029"],
)
@pytest.mark.parametrize("position", ["middle", "end"])
def test_mail_safe_t01_header_controls_refused(control: str, position: str) -> None:
    subject = "Hello" + control + ("Injected" if position == "middle" else "")
    with pytest.raises(ValidationError):
        message(subject=subject)


@pytest.mark.parametrize(
    "subject", ["", "Bienvenue à SBAM", "欢迎使用 SBAM", "Welcome 👩‍💻", "A" * 255]
)
def test_mail_safe_t02_printable_unicode_and_existing_subject_boundaries(subject: str) -> None:
    assert message(subject=subject).subject == subject


@pytest.mark.parametrize(
    "template",
    [
        "",
        "../invitation",
        "invitation/../secret",
        "/etc/passwd",
        r"C:\template",
        r"a\b",
        "invitation.txt.j2",
        "welcome\r\nBcc:x",
        "welcome\0",
        "欢迎",
        "a b",
        "a\u2028b",
    ],
)
def test_mail_safe_t03_template_paths_controls_and_nonidentifiers_refused(template: str) -> None:
    with pytest.raises(ValidationError):
        message(template=template)


@pytest.mark.parametrize(
    "template", ["invitation", "invitation-v2", "Invite_2026", "_partial", "a" * 128]
)
def test_mail_safe_t04_plain_catalog_identifiers_preserve_compatibility(template: str) -> None:
    assert message(template=template).template == template


@pytest.mark.parametrize("field,value", [("subject", "s" * 256), ("template", "t" * 129)])
def test_mail_safe_t05_existing_length_caps_remain(field: str, value: str) -> None:
    with pytest.raises(ValidationError):
        message(**{field: value})
