"""Read views of certification and versions (#134, E14.6): the certification tree, one frozen
version with its lineage, and the diff of two versions.

Everything shown is a stored value: states, certificate ids and hashes from `certifications`, the
Sub-Skills and their bundles from the sealed Workflow manifest of a version, the lineage from the
version row, its SOW version and that SOW's knowledge version, and the newest `EXPORTED` audit row.
Nothing is computed for display. Every read is tenant- and project-scoped (another tenant, an
unassigned FDE or a foreign id: 404).
"""

import uuid
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from pydantic import ValidationError
from sbam_contracts.manifest import WorkflowManifest
from sbam_contracts.state_machines import AgentState, SubSkillState, WorkflowState
from sbam_contracts.workflow_versions import (
    CertificationNode,
    CertificationTree,
    Lineage,
    LineageDocument,
    LineageExport,
    NodeEvidence,
    SkillChange,
    VersionDiff,
    VersionSkill,
    WorkflowVersionDetail,
)
from sqlalchemy.orm import Session

from sbam_api.artifacts.models import ArtifactKind
from sbam_api.artifacts.repository import ArtifactRepository
from sbam_api.audit.repository import entity_history
from sbam_api.builds.repository import CodeAttemptRepository
from sbam_api.certifications.models import CertificationLevel, CertificationRow
from sbam_api.certifications.repository import CertificationRepository
from sbam_api.core.auth import CurrentUser
from sbam_api.core.conventions import not_found
from sbam_api.db.repository import TenantContext
from sbam_api.isatvon.repository import MacroSkillRepository, SubSkillRepository
from sbam_api.manifests.models import WorkflowManifestRow
from sbam_api.manifests.repository import WorkflowManifestRepository
from sbam_api.sow.repository import SowVersionRepository
from sbam_api.versioning import numbers
from sbam_api.versioning.models import WorkflowVersionRow
from sbam_api.versioning.repository import WorkflowVersionRepository
from sbam_api.versioning.service import _view
from sbam_api.workflows.models import Workflow
from sbam_api.workflows.repository import WorkflowRepository

CERTIFIED_SUB = frozenset({SubSkillState.CERTIFIED.value, SubSkillState.FROZEN.value})
CERTIFIED_MACRO = frozenset({AgentState.CERTIFIED.value, AgentState.FROZEN.value})
CERTIFIED_WORKFLOW = frozenset({WorkflowState.CERTIFIED.value, WorkflowState.FROZEN.value})
EXPORTED = "EXPORTED"


def _workflow(session: Session, ctx: TenantContext, workflow_id: uuid.UUID) -> Workflow:
    workflow: Workflow | None = WorkflowRepository(session, ctx).get(workflow_id)
    if workflow is None:
        raise not_found()
    return workflow


def _manifests(
    session: Session, ctx: TenantContext, workflow_id: uuid.UUID
) -> dict[uuid.UUID, WorkflowManifestRow]:
    return {r.id: r for r in WorkflowManifestRepository(session, ctx).history(workflow_id)}


def _skills(row: WorkflowManifestRow | None) -> list[VersionSkill]:
    if row is None:
        return []
    try:
        manifest = WorkflowManifest.model_validate(row.manifest)
    except (ValidationError, ValueError):
        return []
    out: list[VersionSkill] = []
    for agent in manifest.macro_skills:
        for skill in agent.skills:
            cert: uuid.UUID | None = None
            try:
                cert = uuid.UUID(skill.certification_id) if skill.certification_id else None
            except ValueError:
                cert = None
            out.append(
                VersionSkill(
                    skill_id=skill.skill_id,
                    bundle_sha256=skill.bundle_sha256,
                    certification_id=cert,
                )
            )
    return sorted(out, key=lambda s: s.skill_id)


def _version_of_certificate(
    versions: Iterable[WorkflowVersionRow], manifests: dict[uuid.UUID, WorkflowManifestRow]
) -> dict[uuid.UUID, str]:
    """certificate id -> the oldest frozen version whose manifest names it."""
    found: dict[uuid.UUID, str] = {}
    for row in sorted(versions, key=lambda r: (r.major, r.patch)):
        for skill in _skills(manifests.get(row.workflow_manifest_id)):
            if skill.certification_id is not None:
                found.setdefault(skill.certification_id, row.version)
    return found


def _when(value: Any) -> datetime | None:
    return value if isinstance(value, datetime) else None


def _evidence(cert: CertificationRow | None) -> NodeEvidence | None:
    if cert is None:
        return None
    ev = cert.evidence or {}

    def text(key: str) -> str | None:
        value = ev.get(key)
        return str(value) if value is not None else None

    return NodeEvidence(
        code_attempt_id=text("code_attempt_id"),
        test_run_id=text("test_run_id"),
        sandbox_run_id=text("sandbox_run_id"),
        bundle_sha256=text("bundle_sha256"),
    )


def certification_tree(
    session: Session, user: CurrentUser, project_id: uuid.UUID, workflow_id: uuid.UUID
) -> CertificationTree:
    ctx = user.context(project_id)
    workflow = _workflow(session, ctx, workflow_id)
    certs = CertificationRepository(session, ctx)
    attempts = CodeAttemptRepository(session, ctx)
    versions = WorkflowVersionRepository(session, ctx).of_workflow(workflow_id)
    by_certificate = _version_of_certificate(versions, _manifests(session, ctx, workflow_id))

    def reused_from(cert: CertificationRow | None) -> str | None:
        source = cert.reused_from_id if cert is not None else None
        return by_certificate.get(source) if source is not None else None

    subs_by_macro: dict[uuid.UUID, list[CertificationNode]] = {}
    for sub in SubSkillRepository(session, ctx).of_workflow(workflow_id):
        bundled = [a for a in attempts.of_sub_skill(workflow_id, sub.id) if a.bundle_sha256]
        bundle = bundled[-1].bundle_sha256 if bundled else None
        cert = (
            certs.find(CertificationLevel.SUB_SKILL.value, sub.id, f"sha256:{bundle}")
            if bundle
            else None
        )
        certified = cert is not None and sub.state in CERTIFIED_SUB
        subs_by_macro.setdefault(sub.macro_skill_id, []).append(
            CertificationNode(
                kind="SUB_SKILL",
                id=sub.id,
                name=sub.skill_id,
                state=sub.state,
                certified=certified,
                certification_id=cert.id if certified and cert else None,
                content_sha256=cert.content_sha256 if certified and cert else None,
                certified_at=_when(cert.certified_at) if certified and cert else None,
                reused_from_version=reused_from(cert) if certified else None,
                evidence=_evidence(cert) if certified else None,
            )
        )

    macros: list[CertificationNode] = []
    for macro in MacroSkillRepository(session, ctx).of_workflow(workflow_id):
        children = sorted(subs_by_macro.get(macro.id, []), key=lambda n: n.name)
        pending = [c.name for c in children if not c.certified]
        cert = certs.latest(CertificationLevel.MACRO_SKILL.value, macro.id)
        # CERTIFIED (or FROZEN after it) per the state machine; the certificate shows when stored.
        certified = macro.state in CERTIFIED_MACRO and not pending and bool(children)
        macros.append(
            CertificationNode(
                kind="MACRO_SKILL",
                id=macro.id,
                name=macro.macro_category,
                state=macro.state,
                certified=certified,
                certification_id=cert.id if certified and cert else None,
                content_sha256=cert.content_sha256 if certified and cert else None,
                certified_at=_when(cert.certified_at) if certified and cert else None,
                pending=pending,
                children=children,
            )
        )
    pending = [m.name for m in macros if not m.certified]
    cert = certs.latest(CertificationLevel.WORKFLOW.value, workflow_id)
    certified = workflow.state in CERTIFIED_WORKFLOW and not pending and bool(macros)
    root = CertificationNode(
        kind="WORKFLOW",
        id=workflow_id,
        name=workflow.name,
        state=workflow.state,
        certified=certified,
        certification_id=cert.id if certified and cert else None,
        content_sha256=cert.content_sha256 if certified and cert else None,
        certified_at=_when(cert.certified_at) if certified and cert else None,
        pending=pending,
        children=macros,
    )
    return CertificationTree(workflow_id=workflow_id, version=workflow.version, root=root)


def _row(
    session: Session, ctx: TenantContext, workflow_id: uuid.UUID, version: str
) -> WorkflowVersionRow:
    for row in WorkflowVersionRepository(session, ctx).of_workflow(workflow_id):
        if row.version == version:
            return row
    raise not_found()


def _export(session: Session, ctx: TenantContext, workflow_id: uuid.UUID, version: str) -> Any:
    for logged in reversed(entity_history(session, ctx.tenant_id, "workflow", str(workflow_id))):
        after = logged.after or {}
        if logged.action != EXPORTED or after.get("version") != version:
            continue
        artifact = ArtifactRepository(session, ctx).find(str(after.get("storage_key")))
        if artifact is None or artifact.kind != ArtifactKind.EXPORT.value:
            return None
        return LineageExport(
            storage_key=artifact.storage_key, sha256=artifact.sha256, size=artifact.size
        )
    return None


def _lineage(
    session: Session, ctx: TenantContext, row: WorkflowVersionRow, manifest_sha256: str | None
) -> Lineage:
    # Imported here: the knowledge package imports modules that import this one.
    from sbam_api.knowledge.graph import list_versions

    sow = SowVersionRepository(session, ctx).get(row.sow_version_id)
    knowledge_id = getattr(sow, "knowledge_version_id", None) if sow is not None else None
    documents: list[LineageDocument] = []
    knowledge_version: int | None = None
    if knowledge_id is not None:
        for kv in list_versions(session, ctx).versions:
            if kv.id == knowledge_id:
                knowledge_version = kv.version
                documents = [
                    LineageDocument(document_version_id=d.document_version_id, title=d.title)
                    for d in kv.documents
                ]
    return Lineage(
        documents=documents,
        knowledge_version_id=knowledge_id,
        knowledge_version=knowledge_version,
        sow_version_id=row.sow_version_id,
        sow_version=getattr(sow, "version", None) if sow is not None else None,
        workflow_manifest_id=row.workflow_manifest_id,
        manifest_sha256=manifest_sha256,
        export=_export(session, ctx, row.workflow_id, row.version),
    )


def version_detail(
    session: Session, user: CurrentUser, project_id: uuid.UUID, workflow_id: uuid.UUID, version: str
) -> WorkflowVersionDetail:
    ctx = user.context(project_id)
    _workflow(session, ctx, workflow_id)
    row = _row(session, ctx, workflow_id, version)
    manifests = _manifests(session, ctx, workflow_id)
    manifest = manifests.get(row.workflow_manifest_id)
    rows = WorkflowVersionRepository(session, ctx).of_workflow(workflow_id)
    newest = max(((r.major, r.patch) for r in rows), default=(row.major, row.patch))
    return WorkflowVersionDetail(
        version=_view(row, (row.major, row.patch) < newest),
        skills=_skills(manifest),
        lineage=_lineage(session, ctx, row, manifest.sha256 if manifest else None),
    )


def version_diff(
    session: Session,
    user: CurrentUser,
    project_id: uuid.UUID,
    workflow_id: uuid.UUID,
    version: str,
    other: str,
) -> VersionDiff:
    ctx = user.context(project_id)
    _workflow(session, ctx, workflow_id)
    a, b = _row(session, ctx, workflow_id, version), _row(session, ctx, workflow_id, other)
    if numbers.parse(a.version) > numbers.parse(b.version):
        a, b = b, a
    manifests = _manifests(session, ctx, workflow_id)
    before = {s.skill_id: s.bundle_sha256 for s in _skills(manifests.get(a.workflow_manifest_id))}
    after = {s.skill_id: s.bundle_sha256 for s in _skills(manifests.get(b.workflow_manifest_id))}
    changed: list[SkillChange] = []
    unchanged = 0
    for skill_id in sorted(before.keys() | after.keys()):
        if skill_id not in before:
            changed.append(
                SkillChange(skill_id=skill_id, change="ADDED", to_bundle=after[skill_id])
            )
        elif skill_id not in after:
            changed.append(
                SkillChange(skill_id=skill_id, change="REMOVED", from_bundle=before[skill_id])
            )
        elif before[skill_id] != after[skill_id]:
            changed.append(
                SkillChange(
                    skill_id=skill_id,
                    change="CHANGED",
                    from_bundle=before[skill_id],
                    to_bundle=after[skill_id],
                )
            )
        else:
            unchanged += 1
    return VersionDiff(
        from_version=a.version, to_version=b.version, changed=changed, unchanged=unchanged
    )
