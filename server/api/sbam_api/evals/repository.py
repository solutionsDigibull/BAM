"""Tenant-scoped reads for Admin Evals (#1245): the latest test run of each Sub-Skill."""

import uuid
from dataclasses import dataclass
from datetime import datetime

from sbam_api.db.repository import TenantScopedRepository
from sbam_api.testruns.models import TestRunRow

RECENT = 5000  # runs read per request: the latest run per Sub-Skill is among them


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
        """Each Sub-Skill's newest run in the caller's tenant (every project)."""
        query = self._scoped().order_by(TestRunRow.created_at.desc()).limit(RECENT)
        seen: set[uuid.UUID] = set()
        out: list[RunFact] = []
        for run in self.session.scalars(query):
            if run.sub_skill_id in seen:
                continue
            seen.add(run.sub_skill_id)
            out.append(
                RunFact(
                    run.project_id,
                    run.sub_skill_id,
                    run.state,
                    run.total,
                    run.passed,
                    run.created_at,
                )
            )
        return out
