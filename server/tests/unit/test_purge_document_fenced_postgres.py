# ruff: noqa: S106, S608, E501, RUF100, RUF059, F811, F401
"""`purge_document`/`list_purgeable_documents` (ingest/purge_activities.py) under Bar 2, on real
PostgreSQL: `PurgeDeleted` is a single daily system run spanning every tenant, so instead of a
customer job-run grant it mints its own per-(tenant, round) `purge_deleted` system grant
(`mint_system_grant`) in `list_purgeable_documents`, which `purge_document` then commits under via
`fenced_rerun`. Evidence: an authorized round mints exactly one grant row and purges once; a retry of
the same round (of either activity) is a true no-write replay under that SAME grant row, not a second
one; a revoked or never-minted (unregistered) run writes nothing.
"""

import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sbam_api.core.auth import CurrentUser
from sbam_api.ingest import retention
from sbam_api.ingest.models import Document, DocumentVersion
from sbam_contracts.documents import PurgeOutcome, PurgeRequest, PurgeTarget
from sbam_workers import fenced, mirror
from sbam_workers.ingest import purge_activities
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool
from temporalio.exceptions import ApplicationError
from test_central_authority_postgres import A, World, w
from test_job_command_postgres import rig  # noqa: F401

pytest_plugins = ("test_project_tenant_root_postgres",)


def _user(project: uuid.UUID) -> CurrentUser:
    return CurrentUser(
        user_id=uuid.uuid4(),
        keycloak_sub="sub-fde",
        tenant_id=A,
        roles=frozenset({"sbam-fde"}),
        assigned_project_ids=frozenset({project}),
    )


def _seeded_deleted_document(seed: sessionmaker[Session], project: uuid.UUID) -> uuid.UUID:
    """A real, soft-deleted, due-for-purge Document: one DELETED version, `purge_after` in the past."""
    with seed() as s:
        document = Document(tenant_id=A, project_id=project, title="spec.pdf")
        s.add(document)
        s.flush()
        s.add(
            DocumentVersion(
                tenant_id=A, project_id=project, document_id=document.id,
                storage_key=f"{A}/{project}/uploads/{'a' * 64}", sha256="a" * 64,
                size=10, mime="application/pdf", state="PARSED",
            )
        )  # fmt: skip
        s.commit()
        document_id = document.id
    with seed() as s:
        retention.delete_document(
            s, _user(project), project, document_id, retention.NoUsage(),
            now=datetime.now(UTC) - timedelta(days=100),
        )  # fmt: skip
        s.commit()
    return document_id


def _grant_count(w: World, workflow_id: str, run_id: str) -> int:
    with w.root() as c:
        return int(
            c.execute(
                "SELECT count(*) FROM sbam.job_run_grants WHERE tenant_id=%s"
                " AND temporal_workflow_id=%s AND temporal_run_id=%s",
                (A, workflow_id, run_id),
            ).fetchone()[0]
        )


def _audit_count(w: World, document_id: uuid.UUID) -> int:
    with w.root() as c:
        return int(
            c.execute(
                "SELECT count(*) FROM sbam.audit_log WHERE action='DOCUMENT_PURGED'"
                " AND entity_id=%s",
                (str(document_id),),
            ).fetchone()[0]
        )


@pytest.fixture
def pool(rig: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> Any:
    from sbam_api.db import platform_jobs
    from sbam_api.storage.local import LocalDiskBackend

    w, checkout, project = rig
    checkout.job_tenants = lambda: [A]  # `for_each_tenant`'s routed branch: this rig is tenant A
    monkeypatch.setattr(mirror, "_sessions", checkout)
    monkeypatch.setattr(platform_jobs, "RoutedSessions", type(checkout))
    monkeypatch.setattr(fenced, "RoutedSessions", type(checkout))
    monkeypatch.setattr(purge_activities, "_backend", lambda: LocalDiskBackend(tmp_path))
    seed = sessionmaker(
        create_engine(
            w.db.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
        ),
        expire_on_commit=False,
    )
    return w, checkout, project, seed


def _req(project: uuid.UUID, document_id: uuid.UUID, round_: int) -> PurgeRequest:
    return PurgeRequest(
        target=PurgeTarget(tenant_id=A, project_id=project, document_id=document_id),
        as_of=datetime.now(UTC),
        round=round_,
    )


def test_pd01_an_authorized_round_mints_once_and_purges_once_and_a_retry_replays(
    pool: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    w, checkout, project, seed = pool
    document_id = _seeded_deleted_document(seed, project)
    workflow_id = "purge-deleted-test-pd01"
    monkeypatch.setattr(
        purge_activities.activity,
        "info",
        lambda: SimpleNamespace(workflow_id=workflow_id, workflow_run_id="run"),
    )
    from sbam_contracts.runs import purge_round_run_id

    run_id = str(purge_round_run_id(A, 0))

    targets = purge_activities.list_purgeable_documents(datetime.now(UTC), [], 0)
    assert any(t.document_id == document_id for t in targets)
    assert _grant_count(w, workflow_id, run_id) == 1

    # A retry of the SAME round (list activity re-run by Temporal): no second grant row.
    purge_activities.list_purgeable_documents(datetime.now(UTC), [], 0)
    assert _grant_count(w, workflow_id, run_id) == 1

    outcome = purge_activities.purge_document(_req(project, document_id, 0))
    assert outcome == PurgeOutcome.PURGED
    assert _audit_count(w, document_id) == 1
    assert _grant_count(w, workflow_id, run_id) == 1  # still the one grant, not a second

    # A retry of purge_document itself: the journal slot already committed, so this replays
    # (a read, rolled back) rather than writing again - and purge_document's own business is
    # idempotent by natural key regardless (nothing left pending -> SKIPPED).
    replay = purge_activities.purge_document(_req(project, document_id, 0))
    assert replay == PurgeOutcome.SKIPPED
    assert _audit_count(w, document_id) == 1


def test_pd02_a_revoked_or_unregistered_round_writes_nothing(
    pool: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    w, checkout, project, seed = pool
    unregistered_doc = _seeded_deleted_document(seed, project)
    revoked_doc = _seeded_deleted_document(seed, project)
    workflow_id = "purge-deleted-test-pd02"
    monkeypatch.setattr(
        purge_activities.activity,
        "info",
        lambda: SimpleNamespace(workflow_id=workflow_id, workflow_run_id="run"),
    )
    from sbam_contracts.runs import purge_round_run_id

    # Unregistered: round 7 was never listed, so no grant was ever minted for it.
    with pytest.raises(ApplicationError, match="no longer authorized"):
        purge_activities.purge_document(_req(project, unregistered_doc, 7))
    assert _audit_count(w, unregistered_doc) == 0

    # Revoked: round 0 is minted (via list_purgeable_documents), then revoked before the purge.
    purge_activities.list_purgeable_documents(datetime.now(UTC), [], 0)
    run_id = str(purge_round_run_id(A, 0))
    with w.as_("a_cmd", autocommit=True) as c:
        c.execute(
            "SELECT bam_auth.revoke_job_run_v1(NULL,%s,%s,'cancelled')", (workflow_id, run_id)
        )
    with pytest.raises(ApplicationError, match="no longer authorized"):
        purge_activities.purge_document(_req(project, revoked_doc, 0))
    assert _audit_count(w, revoked_doc) == 0


def test_pd03_a_tenant_not_active_mints_no_grant_so_the_round_purges_nothing(
    pool: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Tenant suspended before the round's grant exists: `mint_system_grant` itself refuses
    (`job_system_scopes`'s own tenant-ACTIVE check), so `_mint_purge_grant` swallows it and simply
    mints nothing - the tenant's documents then refuse at `purge_document` exactly like a revoked
    run, with 0 writes, never an exception that would stop the other tenants in the same round."""
    w, checkout, project, seed = pool
    document_id = _seeded_deleted_document(seed, project)
    workflow_id = "purge-deleted-test-pd03"
    monkeypatch.setattr(
        purge_activities.activity,
        "info",
        lambda: SimpleNamespace(workflow_id=workflow_id, workflow_run_id="run"),
    )
    with w.root() as c:
        c.execute("UPDATE sbam.tenants SET status='SUSPENDED' WHERE id=%s", (A,))
    try:
        targets = purge_activities.list_purgeable_documents(datetime.now(UTC), [], 0)
        assert any(t.document_id == document_id for t in targets)  # listing itself is unaffected
        with pytest.raises(ApplicationError, match="no longer authorized"):
            purge_activities.purge_document(_req(project, document_id, 0))
        assert _audit_count(w, document_id) == 0
    finally:
        with w.root() as c:
            c.execute("UPDATE sbam.tenants SET status='ACTIVE' WHERE id=%s", (A,))
