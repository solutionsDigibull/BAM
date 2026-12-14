"""#1544: the project row lock must not block the foreign-key check of a row that references it.

A start route holds `ProjectRepository.get_for_update` across the Temporal call while `start_run`
inserts the `temporal_runs` row on the request's other connection. Since the lineage foreign keys
(0090) that INSERT takes FOR KEY SHARE on the project row, which FOR UPDATE blocks: it timed out on
the route's own lock, and the start answered 409 after the run had begun. FOR NO KEY UPDATE is the
lock for a row whose key is not changed. These tests need no database; the real lock behaviour is
in tests/integration/test_1544_project_lock_db.py.
"""

import uuid

from sbam_api.db.repository import TenantContext
from sbam_api.projects.repository import ProjectRepository
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

TENANT, PROJECT = uuid.uuid4(), uuid.uuid4()


def _sql() -> str:
    repo = ProjectRepository(Session(), TenantContext(TENANT))
    dialect = postgresql.dialect()  # type: ignore[no-untyped-call]
    return str(repo.lock_query(PROJECT).compile(dialect=dialect))


def test_1544_t01_the_project_lock_is_for_no_key_update() -> None:
    sql = _sql()
    assert sql.rstrip().endswith("FOR NO KEY UPDATE")
    assert "FOR KEY SHARE" not in sql


def test_1544_t02_the_project_lock_stays_scoped_to_the_tenant_and_the_project() -> None:
    sql = _sql()
    assert "projects.tenant_id = %(tenant_id_1)s" in sql
    assert "projects.id = %(id_1)s" in sql
