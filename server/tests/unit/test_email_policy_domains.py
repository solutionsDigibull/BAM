"""Tenant email-domain policy: normalisation, exact match, platform denylist (RED packet §3, §8)."""

import pytest
from pydantic import ValidationError
from sbam_contracts.email_policy import (
    DOMAIN_SHAPE,
    EmailPolicyMode,
    EmailPolicyPut,
    domain_of,
    eligible,
    normalise_domain,
)

ANY, ALLOW = EmailPolicyMode.ANY, EmailPolicyMode.ALLOWLIST


@pytest.mark.parametrize(
    ("raw", "stored"),
    [
        ("gmail.com", "gmail.com"),
        ("GMail.COM", "gmail.com"),
        ("Mail.Example.ORG", "mail.example.org"),
        ("bücher.de", "xn--bcher-kva.de"),
        ("BÜCHER.de", "xn--bcher-kva.de"),
        ("xn--bcher-kva.de", "xn--bcher-kva.de"),
        ("例え.jp", "xn--r8jz45g.jp"),
        ("a-b.example.com", "a-b.example.com"),
        ("a" * 63 + ".com", "a" * 63 + ".com"),
    ],
)
def test_normalise_to_lowercase_a_labels(raw: str, stored: str) -> None:
    assert normalise_domain(raw) == stored
    assert DOMAIN_SHAPE.fullmatch(stored)


@pytest.mark.parametrize(
    "bad",
    [
        "",
        " gmail.com",
        "gmail.com ",
        "gmail .com",
        "gmail.com.",  # trailing dot
        "gmail.com。",  # ideographic full stop is a trailing dot too
        ".gmail.com",
        "gmail..com",
        "gmail",  # single label
        "-gmail.com",
        "gmail-.com",
        "gm_ail.com",
        "gmail.com/path",
        "user@gmail.com",  # @ in the domain
        "gmail.com:25",
        "[127.0.0.1]",
        "127.0.0.1",
        "1.2.3.4",
        "example.123",  # an all-digit top-level label is never a name (the database refuses it too)
        "::1",
        "a" * 64 + ".com",  # label over 63
        ".".join(["a" * 50] * 6) + ".com",  # over 253
        "gmail.com\n",
        "gmail\x00.com",
        "xn--.com",
    ],
)
def test_malformed_domains_are_refused(bad: str) -> None:
    with pytest.raises(ValueError):
        normalise_domain(bad)


def test_non_text_is_refused() -> None:
    with pytest.raises(ValueError):
        normalise_domain(None)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("email", "domain"),
    [
        ("a@gmail.com", "gmail.com"),
        ("A.B@Gmail.COM", "gmail.com"),
        ("a@b@gmail.com", "gmail.com"),  # the text after the LAST @
    ],
)
def test_domain_of_is_the_text_after_the_last_at(email: str, domain: str) -> None:
    assert domain_of(email) == domain


@pytest.mark.parametrize("bad", ["gmail.com", "@gmail.com", "a@", "a@gmail", "a@1.2.3.4", ""])
def test_domain_of_refuses_malformed_addresses(bad: str) -> None:
    with pytest.raises(ValueError):
        domain_of(bad)


@pytest.mark.parametrize(
    "email",
    [
        "a@evil-gmail.com",
        "a@gmail.com.evil.com",
        "a@sub.gmail.com",
        "a@gmail.co",
        "a@xgmail.com",
        "a@gmail.com.",
        "gmail.com@evil.com",
        "a@evil.com@gmail.com.evil.com",
    ],
)
def test_suffix_and_lookalike_bypasses_do_not_match(email: str) -> None:
    assert not eligible(email, ALLOW, ["gmail.com"])


def test_exact_domain_matches_case_insensitively() -> None:
    assert eligible("a@GMAIL.com", ALLOW, ["gmail.com"])
    assert eligible("a@xn--bcher-kva.de", ALLOW, [normalise_domain("bücher.de")])


def test_mode_any_admits_everything_but_the_platform_denylist() -> None:
    assert eligible("a@anything.example", ANY, [])
    assert not eligible("a@banned.example", ANY, [], ["banned.example"])


def test_platform_denylist_wins_over_a_tenant_allow() -> None:
    assert not eligible("a@gmail.com", ALLOW, ["gmail.com"], ["gmail.com"])


def test_two_tenants_may_both_allow_gmail() -> None:
    assert eligible("a@gmail.com", ALLOW, ["gmail.com"]) and eligible(
        "b@gmail.com", ALLOW, ["gmail.com", "x.io"]
    )


def test_an_empty_allowlist_admits_nobody() -> None:
    assert not eligible("a@gmail.com", ALLOW, [])


def test_any_doubt_is_not_eligible() -> None:
    assert not eligible("not-an-email", ANY, [])
    assert not eligible("a@gmail.com", "bogus", [])  # type: ignore[arg-type]


def test_put_normalises_dedupes_and_caps() -> None:
    body = EmailPolicyPut.model_validate(
        {"mode": "allowlist", "domains": [{"domain": "BÜCHER.de", "kind": "company"}]}
    )
    assert body.domains[0].domain == "xn--bcher-kva.de"
    with pytest.raises(ValidationError):
        EmailPolicyPut.model_validate(
            {
                "mode": "allowlist",
                "domains": [
                    {"domain": "gmail.com", "kind": "public"},
                    {"domain": "GMAIL.com", "kind": "company"},
                ],
            }
        )
    with pytest.raises(ValidationError):
        EmailPolicyPut.model_validate(
            {"mode": "allowlist", "domains": [{"domain": "x", "kind": "public"}]}
        )
    with pytest.raises(ValidationError):
        EmailPolicyPut.model_validate({"mode": "any", "extra": 1})
