"""The `tenants` row that every integration fixture needs before it adds a project.

`projects.tenant_id` references `tenants` (migration 0084), so a fixture that invents a tenant id
and goes straight to `Project(...)` fails with `fk_projects_tenant_id_tenants`. Call
`ensure_tenant` first; the seeding helpers (`a_sow`, `certify_seed`) already do.
"""

import uuid

from sbam_api.identity.models import Tenant
from sqlalchemy.orm import Session


def ensure_tenant(s: Session, tenant: uuid.UUID) -> None:
    """Create the tenant on first use (flushed, not committed); a no-op when it exists."""
    if s.get(Tenant, tenant) is None:
        s.add(Tenant(id=tenant, name=f"it-{tenant}"))
        s.flush()
