"""Load BuLLM samples (#1355): `POST /admin/masters/samples`.

One click fills a tenant's masters with the BuLLM reference workbook (3 organisations, 8 skills,
8 agents, 173 tools, 41 rules), packaged as `bullm_samples.json` (the UI team's BuLLM Masters
workbook, mapped column by column onto the 0.3 payloads; the three tool ids the workbook
repeats load their repeat under a fixed "-2" id). Each master goes through the bulk path
(`bulk.bulk_rows`, upsert), so a row whose id exists is skipped or reported, never overwritten,
and a second load writes nothing. Rules keep their workbook status, "Proposed", so they arrive as
drafts and reach knowledge or SOW only once approved. Each created row is audited like a single
create; the load itself writes MASTER_SAMPLES_LOADED.
"""

import json
from functools import cache
from importlib.resources import files

from sbam_contracts.masters import MasterType
from sbam_contracts.masters_v03 import MasterBulkRequest, MasterSamplesReport
from sqlalchemy.orm import Session

from sbam_api.audit.repository import record
from sbam_api.core.auth import CurrentUser
from sbam_api.masters.bulk import bulk_rows
from sbam_api.masters.service import _correlation

# Organisations and skills first, so the rules' references resolve once loaded.
ORDER = (
    MasterType.ORGANIZATION,
    MasterType.SKILLS,
    MasterType.AGENTS,
    MasterType.TOOLING,
    MasterType.RULES,
)


@cache
def sample_rows() -> dict[MasterType, list[dict[str, str]]]:
    raw = json.loads(files("sbam_api.masters").joinpath("bullm_samples.json").read_text("utf-8"))
    return {MasterType(k): rows for k, rows in raw.items()}


def load_samples(
    session: Session, user: CurrentUser, *, in_command: bool = False
) -> MasterSamplesReport:
    """Upsert every sample master for the caller's tenant (tenant-level, not a project's)."""
    rows = sample_rows()
    reports = [
        bulk_rows(
            session,
            user,
            mt,
            MasterBulkRequest(mode="upsert", rows=rows[mt]),
            None,
            in_command=in_command,
        )
        for mt in ORDER
    ]
    record(
        session,
        tenant_id=user.tenant_id,
        actor_id=str(user.user_id),
        action="MASTER_SAMPLES_LOADED",
        entity_type="masters",
        entity_id=None,
        after={r.master_type.value: len(r.created) for r in reports},
        correlation_id=_correlation(),
    )
    if not in_command:
        session.commit()
    return MasterSamplesReport(reports=reports)
