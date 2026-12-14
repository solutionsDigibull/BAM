# ruff: noqa: E501
"""Tenant email-policy commands on the joined customer command. Used only when `app.state.joined_commands`
is set (see `identity/joined_runtime.py`); the default path is `service.py`. The routed path calls the
reviewed `bam_auth` routines: the policy tables have zero generic tenant exposure."""

import uuid

from sbam_contracts.email_policy import EmailPolicyImpact, EmailPolicyPut, EmailPolicyView
from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser
from sbam_api.core.joined_command import run_joined
from sbam_api.email_policy import service
from sbam_api.identity.joined_runtime import JoinedCommandRuntime


def get_via_runtime(
    runtime: JoinedCommandRuntime, user: CurrentUser
) -> tuple[EmailPolicyView, int]:
    return run_joined(
        runtime,
        user,
        service.routed_get,
        command="email_policy_get",
        payload=[],
        key="op-" + uuid.uuid4().hex,
    )


def impact_via_runtime(runtime: JoinedCommandRuntime, user: CurrentUser) -> EmailPolicyImpact:
    return run_joined(
        runtime,
        user,
        service.routed_impact,
        command="email_policy_impact",
        payload=[],
        key="op-" + uuid.uuid4().hex,
    )


def put_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    body: EmailPolicyPut,
    if_match: str | None,
    key: str | None,
) -> tuple[EmailPolicyView, int]:
    """Replace the tenant's policy under the joined command (ADMIN role, tenant-context lease). The routine
    writes the audit row in the same transaction, under the command's operation id."""
    operation = key or "op-" + uuid.uuid4().hex

    def business(session: Session) -> tuple[EmailPolicyView, int]:
        return service.routed_put(session, user, body, if_match, operation)

    return run_joined(
        runtime,
        user,
        business,
        command="email_policy_put",
        payload=[body.model_dump(mode="json"), if_match],
        key=operation,
    )
