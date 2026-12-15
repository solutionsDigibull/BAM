# ruff: noqa: E501
"""Tenant email-domain policy (RED packet P1): read, replace, impact and the invite-time check.

BAM stays invitation-only; this decides which email domains a tenant may INVITE. The same rules run in
two places that must agree: here (the direct path, Python) and in the reviewed `bam_auth` routines
(the routed path, SQL). Every doubt is a refusal: a lookup error never admits.

* The tenant comes from the caller's token, never from the body.
* The ETag is the policy row's `row_version`; a tenant that never saved has no row and reads as 0.
* A PUT replaces the mode and the whole allowlist and writes one EMAIL_POLICY_UPDATED audit row with
  the before and after, in the same transaction. It never revokes or deletes an invitation or a member:
  `impact` lists who the current policy no longer admits and nothing else.
"""

import uuid
from contextlib import nullcontext
from typing import Any

from sbam_contracts.api import ErrorCode
from sbam_contracts.email_policy import (
    DomainEntry,
    DomainKind,
    EmailPolicyDomain,
    EmailPolicyImpact,
    EmailPolicyImpactItem,
    EmailPolicyMode,
    EmailPolicyPut,
    EmailPolicyView,
    eligible,
)
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from sbam_api.audit.repository import record
from sbam_api.core.auth import CurrentUser
from sbam_api.core.conventions import ApiError, check_if_match
from sbam_api.core.logging import correlation_id_var
from sbam_api.db.repository import StaleRowVersion, TenantContext
from sbam_api.email_policy.models import TenantEmailDomain, TenantEmailPolicy
from sbam_api.email_policy.repository import (
    DomainRepository,
    PolicyRepository,
    live_members,
    lock_tenant,
    mode_of,
    pending_invitations,
    platform_denied,
    routed_check,
    routed_read,
    routed_update,
)
from sbam_api.email_policy.repository import (
    routed_impact as routed_impact_rows,
)

IMPACT_LIMIT = 1000
_REFUSED = "authority refused"


def refusal() -> ApiError:
    """Invite time: the admin is told it is the domain policy (they own it; no oracle across tenants)."""
    return ApiError(
        422,
        ErrorCode.EMAIL_DOMAIN_NOT_ALLOWED,
        "This email domain is not allowed by your organisation's email policy",
    )


def _view(row: TenantEmailPolicy | None, domains: list[TenantEmailDomain]) -> EmailPolicyView:
    return EmailPolicyView(
        mode=mode_of(row),
        domains=[
            EmailPolicyDomain(domain=d.domain, kind=DomainKind(d.kind), added_at=d.created_at)
            for d in domains
        ],
        is_default=row is None,
    )


def get(session: Session, user: CurrentUser) -> tuple[EmailPolicyView, int]:
    ctx = user.context()
    row = PolicyRepository(session, ctx).row()
    domains = DomainRepository(session, ctx).all() if row is not None else []
    return _view(row, domains), 0 if row is None else row.row_version


def put(
    session: Session, user: CurrentUser, body: EmailPolicyPut, if_match: str | None
) -> tuple[EmailPolicyView, int]:
    try:
        out = apply_put(session, user, body, if_match)
        session.commit()
    except IntegrityError:  # both saw "no row"; the other writer's insert won
        session.rollback()
        raise StaleRowVersion() from None
    return out


def apply_put(
    session: Session,
    user: CurrentUser,
    body: EmailPolicyPut,
    if_match: str | None,
    correlation_id: str | None = None,
    savepoint: bool = False,
) -> tuple[EmailPolicyView, int]:
    """The change and its audit row, NO commit. A first-save race loses precisely (412)."""
    ctx = user.context()
    policies, domains = PolicyRepository(session, ctx), DomainRepository(session, ctx)
    lock_tenant(session, ctx.tenant_id, shared=False)
    row = policies.row(for_update=True)
    check_if_match(if_match, 0 if row is None else row.row_version)
    existing = domains.all()
    before = {
        "mode": mode_of(row).value,
        "domains": [{"domain": d.domain, "kind": d.kind} for d in existing],
    }
    for d in existing:
        session.delete(d)
    session.flush()
    for entry in body.domains:
        domains.add(
            TenantEmailDomain(
                domain=entry.domain, kind=entry.kind.value, created_by=str(user.user_id)
            )
        )
    if row is None:
        try:
            with session.begin_nested() if savepoint else nullcontext():
                row = policies.add(
                    TenantEmailPolicy(mode=body.mode.value, created_by=str(user.user_id))
                )
        except IntegrityError:
            raise StaleRowVersion() from None
    else:
        row.mode = body.mode.value
        policies.update(row, row.row_version)
    record(
        session,
        tenant_id=ctx.tenant_id,
        actor_id=str(user.user_id),
        action="EMAIL_POLICY_UPDATED",
        entity_type="tenant_email_policy",
        entity_id=str(ctx.tenant_id),
        before=before,
        after={
            "mode": body.mode.value,
            "domains": [{"domain": d.domain, "kind": d.kind.value} for d in body.domains],
        },
        correlation_id=correlation_id or correlation_id_var.get() or "unknown",
    )
    session.flush()
    session.refresh(row)
    return _view(row, domains.all()), row.row_version


def check_invite(session: Session, user: CurrentUser, email: str) -> None:
    """Direct path invite-time check: raise 422 unless `email`'s domain is allowed. Fail closed: a
    lookup error propagates (the invite does not proceed) and never admits."""
    ctx = user.context()
    lock_tenant(session, ctx.tenant_id, shared=True)
    row = PolicyRepository(session, ctx).row()
    allowed = (
        [d.domain for d in DomainRepository(session, ctx).all()]
        if row is not None and mode_of(row) is EmailPolicyMode.ALLOWLIST
        else []
    )
    if not eligible(email, mode_of(row), allowed, platform_denied(session)):
        raise refusal()


def activation_allowed(session: Session, tenant_id: uuid.UUID, email: str) -> bool:
    """Direct path, FINAL activation (invitation accept, membership accept, first login): is `email` still
    admitted by the tenant's CURRENT policy? Same rules as the routed routine. False leaves the invitation
    PENDING (the caller rolls back and answers the usual single 404, no oracle); an error propagates.
    """
    ctx = TenantContext(tenant_id, None)
    lock_tenant(session, tenant_id, shared=True)
    row = PolicyRepository(session, ctx).row()
    allowed = (
        [d.domain for d in DomainRepository(session, ctx).all()]
        if row is not None and mode_of(row) is EmailPolicyMode.ALLOWLIST
        else []
    )
    return eligible(email, mode_of(row), allowed, platform_denied(session))


def _impact_against(
    session: Session,
    tenant_id: uuid.UUID,
    mode: EmailPolicyMode,
    allowed: list[str],
    denied: frozenset[str],
) -> EmailPolicyImpact:
    """Pending invitations and members the given mode+allowlist would not admit. Read only, no
    row/table write: shared by impact() (the stored policy) and preview_impact() (a draft)."""
    items: list[EmailPolicyImpactItem] = []
    for inv in pending_invitations(session, tenant_id):
        if not eligible(inv.email, mode, allowed, denied):
            items.append(
                EmailPolicyImpactItem(
                    kind="invitation", id=inv.id, email=inv.email, state=inv.state
                )
            )
    for member in live_members(session, tenant_id):
        address = (
            member.email or ""
        )  # a member with no address cannot be admitted: listed, never hidden
        if not eligible(address, mode, allowed, denied):
            items.append(
                EmailPolicyImpactItem(
                    kind="member", id=member.id, email=address, state=member.status
                )
            )
    return EmailPolicyImpact(
        items=sorted(items, key=lambda i: (i.kind, i.state, i.email))[:IMPACT_LIMIT]
    )


def impact(session: Session, user: CurrentUser) -> EmailPolicyImpact:
    """Pending invitations and members the CURRENT (stored) policy would not admit. Read only."""
    ctx = user.context()
    row = PolicyRepository(session, ctx).row()
    mode = mode_of(row)
    allowed = [d.domain for d in DomainRepository(session, ctx).all()] if row is not None else []
    return _impact_against(session, ctx.tenant_id, mode, allowed, platform_denied(session))


def preview_impact(session: Session, user: CurrentUser, body: EmailPolicyPut) -> EmailPolicyImpact:
    """Pending invitations and members a DRAFT (not yet saved) policy would not admit. Read only:
    evaluates the draft's mode+domains directly, no row or table is read, written or locked - the
    stored policy is untouched either way. P3 (Tenant Admin Security UI): the lock-out-hazard
    warning calls this before a save, direct path only (see tracked follow-up 3)."""
    ctx = user.context()
    allowed = [d.domain for d in body.domains] if body.mode is EmailPolicyMode.ALLOWLIST else []
    return _impact_against(session, ctx.tenant_id, body.mode, allowed, platform_denied(session))


# ---- routed path: the reviewed `bam_auth` routines (tenant from the caller's principal) -----------


def _sqlstate(exc: DBAPIError) -> str | None:
    orig: Any = exc.orig
    return getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)


def expected_version(if_match: str | None) -> int:
    """`If-Match` as the routine's integer (428 missing, 412 malformed)."""
    if not if_match:
        raise ApiError(
            428, ErrorCode.PRECONDITION_REQUIRED, "If-Match header required on this write"
        )
    raw = if_match.strip().removeprefix("W/").strip('"')
    if not raw.isdigit() or len(raw) > 9:
        raise ApiError(
            412, ErrorCode.PRECONDITION_FAILED, "Resource changed since you loaded it; reload"
        )
    return int(raw)


def routed_get(session: Session) -> tuple[EmailPolicyView, int]:
    rows = routed_read(session)
    if not rows:
        raise RuntimeError("email policy read returned no row")
    mode, version = EmailPolicyMode(rows[0].o_mode), int(rows[0].o_version)
    domains = [
        EmailPolicyDomain(domain=r.o_domain, kind=DomainKind(r.o_kind), added_at=r.o_added_at)
        for r in rows
        if r.o_domain is not None
    ]
    return EmailPolicyView(mode=mode, domains=domains, is_default=version == 0), version


def routed_put(
    session: Session,
    user: CurrentUser,
    body: EmailPolicyPut,
    if_match: str | None,
    correlation_id: str,
) -> tuple[EmailPolicyView, int]:
    expected = expected_version(if_match)
    entries: list[DomainEntry] = list(body.domains)
    try:
        routed_update(
            session,
            mode=body.mode.value,
            domains=[e.domain for e in entries],
            kinds=[e.kind.value for e in entries],
            version=expected,
            actor=str(user.user_id),
            correlation=correlation_id[:128],
        )
    except DBAPIError as exc:
        if (
            _sqlstate(exc) == "SBAUT"
        ):  # input was validated here: the only refusal left is a stale version
            raise ApiError(
                412, ErrorCode.PRECONDITION_FAILED, "Resource changed since you loaded it; reload"
            ) from None
        raise
    return routed_get(session)


def routed_impact(session: Session) -> EmailPolicyImpact:
    rows = routed_impact_rows(session)
    return EmailPolicyImpact(
        items=[
            EmailPolicyImpactItem(kind=r.o_kind, id=r.o_id, email=r.o_email, state=r.o_state)
            for r in rows
        ]
    )


def routed_check_invite(session: Session, email: str) -> None:
    """Routed invite-time check (tenant from the principal). Not eligible, NULL or an error: refuse."""
    ok = routed_check(session, email)
    if ok is not True:
        raise refusal()


def routed_allowed(session: Session, email: str) -> bool:
    """Routed boolean check for callers that answer with their own refusal. Only a literal True admits."""
    return routed_check(session, email) is True
