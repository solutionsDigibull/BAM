"""E-SMTP.4: email templates: a name allow-list, a sandbox, escaping, only declared variables."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from sbam_workers.build.codegen.store import default_templates_dir
from sbam_workers.mail.templates import EMAIL_TEMPLATES, EmailTemplateError, render_email

CONTEXT = {
    "tenant_name": "Acme EMS",
    "inviter_name": "Asha Rao",
    "accept_url": "https://sbam.example/invite/accept?t=abc_DEF-123",
    "expires_at": datetime(2026, 12, 5, 9, 30, tzinfo=UTC),
    "roles": ["sbam-admin", "sbam-fde"],
}


def test_esmtp4_t01_the_invitation_renders_text_and_html() -> None:
    mail = render_email("invitation", CONTEXT)
    for part in (mail.text, mail.html):
        assert "Acme EMS" in part and "Asha Rao" in part
        assert "https://sbam.example/invite/accept?t=abc_DEF-123" in part
        assert "sbam-admin, sbam-fde" in part and "2026-12-05 09:30 UTC" in part
    assert mail.html.lstrip().startswith("<!doctype html>")
    assert "&amp;" not in mail.text  # plain text is not escaped


def test_esmtp4_t02_html_is_escaped() -> None:
    evil = {**CONTEXT, "tenant_name": "<script>alert(1)</script>", "inviter_name": 'A" onload="x'}
    mail = render_email("invitation", evil)
    assert "<script>" not in mail.html and "&lt;script&gt;" in mail.html
    assert 'onload="x' not in mail.html and "&#34;" in mail.html


def test_esmtp4_t03_a_link_with_an_ampersand_is_escaped_in_html_only() -> None:
    url = "https://sbam.example/a?x=1&y=2"
    mail = render_email("invitation", {**CONTEXT, "accept_url": url})
    assert url in mail.text and "x=1&amp;y=2" in mail.html


@pytest.mark.parametrize(
    "name",
    [
        "../invitation",
        "../../etc/passwd",
        "/etc/passwd",
        "invitation/../invitation",
        "invitation.html.j2",
        "Invitation",
        "invitation\n",
        "invitation\x00",
        "",
        " invitation",
        "unknown",
        "x" * 200,
    ],
)
def test_esmtp4_f002_a_name_that_is_not_on_the_allow_list_is_refused(name: str) -> None:
    with pytest.raises(EmailTemplateError, match="unknown email template"):
        render_email(name, CONTEXT)


def test_esmtp4_f002_a_name_that_is_not_a_string_is_refused() -> None:
    with pytest.raises(EmailTemplateError):
        render_email(None, CONTEXT)  # type: ignore[arg-type]


@pytest.mark.parametrize("missing", sorted(EMAIL_TEMPLATES["invitation"]))
def test_esmtp4_a_missing_variable_is_an_error_not_an_empty_string(missing: str) -> None:
    context = {k: v for k, v in CONTEXT.items() if k != missing}
    with pytest.raises(EmailTemplateError, match=missing):
        render_email("invitation", context)


@pytest.mark.parametrize(
    "url",
    ["javascript:alert(1)", "data:text/html,x", "//evil.example/x", "ftp://x/y", "/relative", ""],
)
def test_esmtp4_the_accept_link_must_be_http_or_https(url: str) -> None:
    with pytest.raises(EmailTemplateError, match="accept_url"):
        render_email("invitation", {**CONTEXT, "accept_url": url})


def test_esmtp4_roles_must_be_a_list_of_strings() -> None:
    for roles in ("sbam-admin", [1, 2], None):
        with pytest.raises(EmailTemplateError, match="roles"):
            render_email("invitation", {**CONTEXT, "roles": roles})


def test_esmtp4_t06b_a_raw_token_in_the_context_is_never_rendered() -> None:
    mail = render_email("invitation", {**CONTEXT, "token": "RAW-TOKEN-VALUE", "password": "pw"})
    assert "RAW-TOKEN-VALUE" not in mail.text + mail.html and "pw" not in mail.text.split()


def test_esmtp4_the_sandbox_blocks_template_code_from_reaching_python() -> None:
    root = Path(__file__).parent  # a scratch root with a hostile template
    scratch = root / "_esmtp4_scratch" / "email"
    scratch.mkdir(parents=True, exist_ok=True)
    try:
        for ext, body in (
            ("txt.j2", "{{ ''.__class__.__mro__[1].__subclasses__() }}"),
            ("html.j2", "<p>{{ tenant_name }}</p>"),
        ):
            (scratch / f"invitation.{ext}").write_text(body)
        with pytest.raises(EmailTemplateError):
            render_email("invitation", CONTEXT, root=scratch.parent)
    finally:
        for f in scratch.glob("*"):
            f.unlink()
        scratch.rmdir()
        scratch.parent.rmdir()


def test_esmtp4_the_shipped_templates_never_turn_escaping_off() -> None:
    root = default_templates_dir() / "email"
    files = sorted(root.glob("*.j2"))
    # every shipped file belongs to an allow-listed template and every allow-listed one ships both
    # parts
    expected = {f"{n}.{part}.j2" for n in EMAIL_TEMPLATES for part in ("txt", "html")}
    assert {f.name for f in files} == expected
    for file in files:
        body = file.read_text()
        assert "|safe" not in body.replace(" ", "") and "autoescape" not in body
        assert "{% raw" not in body and "{% include" not in body and "{% import" not in body


APPROVAL = {
    "code": "482913",
    "target_email": "new.admin@example.test",
    "tenant_name": "Acme EMS",
    "expires_at": "2026-12-12 12:00 UTC",  # queued by the API; the templates do not print it
    "raw_token": "must-never-render",
}


def test_esmtp4_t20_the_approval_code_mail_renders_text_and_html_with_only_declared_vars() -> None:
    assert EMAIL_TEMPLATES["account_approval"] == {"code", "target_email", "tenant_name"}
    mail = render_email("account_approval", APPROVAL)
    for part in (mail.text, mail.html):
        assert "482913" in part and "new.admin@example.test" in part and "Acme EMS" in part
        assert "must-never-render" not in part and "2026-12-12 12:00" not in part
    assert mail.html.lstrip().startswith("<!doctype html>")


def test_esmtp4_t21_the_approval_mail_without_its_code_is_refused() -> None:
    without = {k: v for k, v in APPROVAL.items() if k != "code"}
    with pytest.raises(EmailTemplateError, match="needs: code"):
        render_email("account_approval", without)
