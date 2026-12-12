"""Tenant-scoped reads for Admin Evals (#1245): the latest test run of each Sub-Skill."""

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from sbam_api.db.repository import TenantScopedRepository
from sbam_api.testruns.models import TestRunRow


@dataclass(frozen=True)
class RunFact:
    project_id: uuid.UUID
    sub_skill_id: uuid.UUID
    state: str
    total: int
    passed: int
    created_at: datetime


class EvalRunRepository(TenantScopedRepository[TestRunRow]):
    model = TestRunRow

    def latest_per_sub_skill(self) -> list[RunFact]:
        """Each Sub-Skill's newest run in the caller's tenant (every project). A single
        most-recent-first row LIMIT would silently drop a Sub-Skill whose newest run falls outside
        that window once the tenant has enough other, more recent runs elsewhere; a per-Sub-Skill
        `row_number()` window (as `TestRunRepository.latest_of_sub_skills` already uses for a known
        id list) ranks within each Sub-Skill instead, so every one is represented regardless of how
        much history the rest of the tenant has."""
        newest_first = func.row_number().over(
            partition_by=TestRunRow.sub_skill_id, order_by=TestRunRow.id.desc()
        )
        ranked = self._scoped().add_columns(newest_first.label("newest")).subquery()
        run = aliased(TestRunRow, ranked)
        rows = self.session.scalars(select(run).where(ranked.c.newest == 1))
        return [
            RunFact(r.project_id, r.sub_skill_id, r.state, r.total, r.passed, r.created_at)
            for r in rows
        ]
