"""Tenant email-domain policy: which email domains a tenant may INVITE (RED packet, P1).

BAM stays invitation-only. This is eligibility, not ownership, not mailbox verification, not
approval and not MFA. Matching is on the exact normalised domain: `evil-gmail.com`,
`gmail.com.evil.com` and `sub.gmail.com` never match `gmail.com`.

Domains are stored and compared as lower-case IDNA (UTS 46) A-labels, no trailing dot. Invite
addresses are already ASCII only (`identity.Email`, #1167), so the routines in the database compare
the text after the last `@` against stored A-labels and need no IDNA of their own; they re-check the
shape (`DOMAIN_SHAPE`) and refuse anything else. This module is the one place that normalises.
"""

import re
from collections.abc import Iterable
from datetime import datetime
from enum import StrEnum
from typing import Any, Final
from uuid import UUID

import idna
from pydantic import BaseModel, ConfigDict, Field, field_validator

from sbam_contracts._jsonschema import contract_schema

DOMAIN_MAX: Final = 253
MAX_DOMAINS: Final = 500
# What the database accepts as a stored or derived domain: LDH A-labels, at least two labels.
DOMAIN_SHAPE: Final = re.compile(
    r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$"
)
_IPV4: Final = re.compile(r"^[0-9.]+$")
# The database refuses a domain whose top-level label is all digits (it would admit `1.2.3.4`).
NUMERIC_TLD: Final = re.compile(r"\.[0-9]+$")
_DOTS: Final = (".", chr(0x3002), chr(0xFF0E), chr(0xFF61))  # full stop and its UTS 46 lookalikes


class EmailPolicyMode(StrEnum):
    ANY = "any"
    ALLOWLIST = "allowlist"


class DomainKind(StrEnum):
    PUBLIC = "public"  # a mailbox provider such as gmail.com: never confers ownership
    COMPANY = "company"


def normalise_domain(value: str) -> str:
    """The stored form of a domain, or ValueError.

    Refuses: empty, non-text, whitespace or control characters, `@`, a trailing dot, empty labels,
    IP literals (v4, v6, bracketed), a single label, over-length, anything IDNA rejects."""
    if not isinstance(value, str) or not value:
        raise ValueError("domain required")
    if any(c.isspace() or ord(c) < 0x20 or ord(c) == 0x7F for c in value):
        raise ValueError("domain has whitespace or control characters")
    if "@" in value or "[" in value or "]" in value or ":" in value:
        raise ValueError("domain is not a bare host name")
    if value.endswith(_DOTS):
        raise ValueError("domain has a trailing dot")
    if _IPV4.fullmatch(value):
        raise ValueError("an IP address is not a domain")
    try:
        ascii_form = idna.encode(value, uts46=True, std3_rules=True).decode("ascii").lower()
    except (idna.IDNAError, UnicodeError):
        raise ValueError("domain is not valid") from None
    if (
        len(ascii_form) > DOMAIN_MAX
        or not DOMAIN_SHAPE.fullmatch(ascii_form)
        or NUMERIC_TLD.search(ascii_form)
    ):
        raise ValueError("domain is not valid")
    if _IPV4.fullmatch(ascii_form.replace("-", "")):
        raise ValueError("an IP address is not a domain")
    return ascii_form


def domain_of(email: str) -> str:
    """The normalised domain of an address: the text after the LAST `@`. ValueError if malformed."""
    if not isinstance(email, str) or email.count("@") < 1:
        raise ValueError("not an email address")
    local, _, domain = email.rpartition("@")
    if not local:
        raise ValueError("not an email address")
    return normalise_domain(domain)


def eligible(
    email: str,
    mode: EmailPolicyMode | str,
    allowed: Iterable[str],
    platform_denied: Iterable[str] = (),
) -> bool:
    """May `email` be invited or activated under this policy? Never raises: any doubt is False.

    The platform denylist is checked first and no tenant setting overrides it. Mode `any`
    admits every other domain; `allowlist` only a domain in `allowed` (exact match)."""
    try:
        domain = domain_of(email)
        mode = EmailPolicyMode(mode)
    except ValueError:
        return False
    if domain in set(platform_denied):
        return False
    return mode is EmailPolicyMode.ANY or domain in set(allowed)


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DomainEntry(_Request):
    domain: str
    kind: DomainKind

    @field_validator("domain")
    @classmethod
    def _normalised(cls, value: str) -> str:
        return normalise_domain(value)


class EmailPolicyPut(_Request):
    """Replaces the tenant's policy. `If-Match` carries the row version (0 while no row exists)."""

    mode: EmailPolicyMode
    domains: list[DomainEntry] = Field(default_factory=list, max_length=MAX_DOMAINS)

    @field_validator("domains")
    @classmethod
    def _unique(cls, value: list[DomainEntry]) -> list[DomainEntry]:
        if len({d.domain for d in value}) != len(value):
            raise ValueError("domains must be unique")
        return value


class EmailPolicyDomain(BaseModel):
    domain: str
    kind: DomainKind
    added_at: datetime | None = None


class EmailPolicyView(BaseModel):
    mode: EmailPolicyMode
    domains: list[EmailPolicyDomain]
    is_default: bool  # no policy row yet: mode `any`, nothing locked out


class EmailPolicyImpactItem(BaseModel):
    kind: str  # "invitation" (pending) or "member" (active or invited user)
    id: UUID
    email: str
    state: str


class EmailPolicyImpact(BaseModel):
    """Who the CURRENT policy would no longer admit. Listing only: nothing is revoked or deleted."""

    items: list[EmailPolicyImpactItem]


def schemas() -> dict[str, dict[str, Any]]:
    """File stem -> JSON Schema, for the committed files under `schemas/email_policy/`."""
    models: dict[str, type[BaseModel]] = {
        "put": EmailPolicyPut,
        "view": EmailPolicyView,
        "impact_item": EmailPolicyImpactItem,
        "impact": EmailPolicyImpact,
    }
    return {stem: contract_schema(model, f"email_policy/{stem}") for stem, model in models.items()}
