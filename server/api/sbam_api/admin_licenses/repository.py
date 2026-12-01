"""Tenant-scoped access to `tenant_licenses` (#1246)."""

from sbam_contracts.admin_licenses import DEFAULT_LICENSES, LicenseRow

from sbam_api.admin_licenses.models import TenantLicenses
from sbam_api.db.repository import TenantScopedRepository


class LicensesRepository(TenantScopedRepository[TenantLicenses]):
    model = TenantLicenses

    def row(self, *, for_update: bool = False) -> TenantLicenses | None:
        query = self._scoped()
        return self.session.scalars(query.with_for_update() if for_update else query).first()

    def current(self) -> tuple[list[LicenseRow], bool]:
        """The tenant's rows and whether they are the defaults (no row yet)."""
        row = self.row()
        if row is None:
            return list(DEFAULT_LICENSES), True
        return [LicenseRow.model_validate(r) for r in row.rows], False
