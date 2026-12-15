"""Real-Postgres acceptance for `list_due_targets` (ingest/purge_activities.py).

Not just "no longer raises": under fixed-LOGIN routing each bound tenant's JOB principal must see
ONLY that tenant's soft-deleted documents (RLS), the combined list must contain every tenant's due
document and nothing else (not-yet-due, restored, and excluded documents stay out), and an unscoped
read must still fail closed. Reuses the owned-socket `world` fixture of
test_platform_jobs_on_postgres.py (tenants A/B, one project each); skipped without its DSN.
Documents are seeded as the fixture owner (the ORM over the maintenance DSN), so the seeding itself
is not subject to RLS.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sbam_api.ingest.models import Document, DocumentVersion
from sbam_api.tenancy.principal_sessions import PrincipalUnavailableError
from sbam_workers.ingest.purge_activities import LIST_LIMIT, list_due_targets
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from test_platform_jobs_on_postgres import (  # noqa: F401
    PROJECT_A,
    PROJECT_B,
    A,
    B,
    World,
    world,
)

NOW = datetime.now(UTC)


def seed(
    world: World,  # noqa: F811
    tenant: uuid.UUID,
    project: uuid.UUID,
    *,
    due: bool = True,
    restored: bool = False,
) -> uuid.UUID:
    url = make_url(world.dsn).set(drivername="postgresql+psycopg", database=world.database)
    engine = create_engine(url.render_as_string(hide_password=False))
    try:
        with Session(engine) as s:
            document = Document(
                tenant_id=tenant,
                project_id=project,
                title="d.pdf",
                deleted_at=None if restored else NOW - timedelta(days=40),
                purge_after=NOW - timedelta(days=1) if due else NOW + timedelta(days=10),
            )
            s.add(document)
            s.flush()
            s.add(
                DocumentVersion(
                    tenant_id=tenant,
                    project_id=project,
                    document_id=document.id,
                    storage_key=f"{tenant}/{project}/uploads/{uuid.uuid4().hex}",
                    sha256="0" * 64,
                    size=1,
                    mime="application/pdf",
                    state="DELETED",
                )
            )
            s.commit()
            return document.id
    finally:
        engine.dispose()


def test_lpd01_each_tenants_due_document_is_listed_with_its_own_tenant_and_project(
    world: World,  # noqa: F811
) -> None:
    doc_a = seed(world, A, PROJECT_A)
    doc_b = seed(world, B, PROJECT_B)
    found = list_due_targets(world.sessions, NOW, [])
    mine = {t.document_id: (t.tenant_id, t.project_id) for t in found}
    assert mine[doc_a] == (A, PROJECT_A)  # the tenant/project come from the row, not the caller
    assert mine[doc_b] == (B, PROJECT_B)


def test_lpd02_the_combined_list_has_only_due_deleted_unexcluded_documents(
    world: World,  # noqa: F811
) -> None:
    due_a = seed(world, A, PROJECT_A)
    not_due = seed(world, B, PROJECT_B, due=False)
    restored = seed(world, A, PROJECT_A, restored=True)
    excluded = seed(world, B, PROJECT_B)
    found = {t.document_id for t in list_due_targets(world.sessions, NOW, [str(excluded)])}
    assert due_a in found
    assert not ({not_due, restored, excluded} & found)


def test_lpd03_one_tenants_session_never_returns_another_tenants_documents(
    world: World,  # noqa: F811
) -> None:
    """RLS isolation on the read itself: each tenant's JOB session, asked directly, sees only its
    own rows even though the query has no tenant filter."""
    from sbam_api.ingest.repository import due_for_purge
    from sbam_api.tenancy.principal_sessions import PrincipalPurpose

    seed(world, A, PROJECT_A)
    seed(world, B, PROJECT_B)
    for tenant in (A, B):
        session = world.sessions.for_tenant(tenant, PrincipalPurpose.JOB)
        try:
            rows = due_for_purge(session, NOW, LIST_LIMIT, [])
        finally:
            session.close()
        assert rows and {d.tenant_id for d in rows} == {tenant}


def test_lpd04_an_unscoped_read_still_fails_closed(world: World) -> None:  # noqa: F811
    from sbam_api.ingest.repository import due_for_purge

    with pytest.raises(PrincipalUnavailableError):
        with world.sessions() as session:
            due_for_purge(session, NOW, LIST_LIMIT, [])
