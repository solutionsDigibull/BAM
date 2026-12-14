"""POST P/sow/revert: the FDE drops the open draft and goes back to the approved SOW.

The way back from `POST P/sow/new-version`. Under the `sows` row lock, in one transaction:

* an APPROVED version must exist (409 NO_APPROVED_SOW) and a draft must be open: the current
  version is not the approved one (409 NOT_IN_REVIEW, as on the impact endpoint: nothing to revert);
* the project must be in SOW review (409 NOT_IN_REVIEW otherwise) and no SOW generation may be
  running, neither the project state nor a `SowRegenerate` run (409 SOW_GENERATING): a run that
  finishes after the revert would write a new draft onto a project that has moved on;
* every open draft newer than the approved version (each save of a draft is a new IN_REVIEW
  version) becomes SUPERSEDED (`discard`; they stay in the history and the diff views), the
  project returns to WORKFLOW_CREATED (`discard_scope_change`; no Workflow is created, the approved
  version's one is shown again) and the current version is the approved one again, which moves the
  ETag the editor saves against;
* audit_log gets SOW_REVERTED with the dropped versions, the restored one and the FDE's reason.

Nothing else changes: the approved version, its Workflow and its Sub-Skills are not touched, and
no pipeline run is started or signalled (a scope change leaves none waiting).
"""

import uuid

from sbam_contracts.api import ErrorCode
from sbam_contracts.runs import RunState, SubjectType
from sbam_contracts.sow_api import SOW_REGENERATE, SowRevertRequest
from sbam_contracts.state_machines import Actor, SowVersionState
from sbam_contracts.state_machines import ProjectPipelineState as P
from sqlalchemy.orm import Session

from sbam_api.audit.repository import record
from sbam_api.core.auth import CurrentUser
from sbam_api.core.conventions import ApiError, etag, not_found
from sbam_api.projects.models import Project
from sbam_api.projects.repository import ProjectRepository
from sbam_api.sow.models import SowVersion
from sbam_api.sow.new_version import no_approved_sow
from sbam_api.sow.regenerate import generating
from sbam_api.sow.repository import SowRepository, SowVersionRepository
from sbam_api.sow.versions import Saved, summary
from sbam_api.state_machine import TransitionCommand, apply_transition
from sbam_api.temporal.repository import TemporalRunRepository

SOW_REVERTED = "SOW_REVERTED"  # audit action


def no_open_draft() -> ApiError:
    return ApiError(
        409,
        ErrorCode.NOT_IN_REVIEW,
        "No draft to revert",
        "The approved version is already the current one.",
    )


def _regenerating(session: Session, user: CurrentUser, project_id: uuid.UUID) -> bool:
    latest = TemporalRunRepository(session, user.context(project_id)).latest_for_subject(
        SubjectType.PROJECT.value, project_id
    )
    return (
        latest is not None
        and latest.type == SOW_REGENERATE
        and latest.state == RunState.RUNNING.value
    )


def revert_to_approved(
    session: Session,
    user: CurrentUser,
    project_id: uuid.UUID,
    body: SowRevertRequest,
    correlation_id: str,
) -> Saved:
    ctx = user.context(project_id)
    sows = SowRepository(session, ctx)
    sow = sows.of_project(for_update=True)
    if sow is None or sow.approved_version_id is None:
        raise no_approved_sow()
    versions = SowVersionRepository(session, ctx)
    approved = versions.get(sow.approved_version_id)
    if approved is None:
        raise no_approved_sow()
    if sow.current_version_id is None or sow.current_version_id == approved.id:
        raise no_open_draft()
    # every save of a draft is a new IN_REVIEW version and the earlier ones stay open: all go
    open_drafts = [
        v
        for v in versions.of_sow(sow.id)
        if v.version > approved.version
        and v.state in (SowVersionState.GENERATED.value, SowVersionState.IN_REVIEW.value)
    ]

    project = ProjectRepository(session, user.context()).get_for_update(project_id)
    if project is None:
        raise not_found()
    if P(project.state) is P.SOW_GENERATING or _regenerating(session, user, project_id):
        raise generating()
    if P(project.state) is not P.SOW_REVIEW:
        raise ApiError(
            409,
            ErrorCode.NOT_IN_REVIEW,
            "The SOW is not in review",
            "Only a draft that is open for review can be reverted.",
        )

    dropped = sorted(v.version for v in open_drafts)  # before the transitions change them
    for model, entity_id, event in (
        *((SowVersion, v.id, "discard") for v in open_drafts),
        (Project, project_id, "discard_scope_change"),
    ):
        apply_transition(
            session,
            ctx,
            TransitionCommand(
                model=model,
                entity_id=entity_id,
                event=event,
                actor=Actor.FDE,
                actor_id=str(user.user_id),
                correlation_id=correlation_id,
            ),
        )
    sow.current_version_id = approved.id
    sows.update(sow, sow.row_version)  # moves the ETag the editor saves against
    record(
        session,
        tenant_id=ctx.tenant_id,
        actor_id=str(user.user_id),
        action=SOW_REVERTED,
        entity_type="sow_version",
        entity_id=str(approved.id),
        correlation_id=correlation_id,
        before={"dropped_versions": dropped},
        after={"version": approved.version, "reason": body.reason},
    )
    session.commit()
    numbers = {r.id: r.version for r in versions.of_sow(sow.id)}
    return Saved(summary(approved, numbers), etag(sow.row_version), created=False)
