"""Tenant-scoped access to `tenant_system_settings` (#1235)."""

from sbam_contracts.admin_settings import DEFAULT_SYSTEM_SETTINGS, SettingRow

from sbam_api.admin_settings.models import TenantSystemSettings
from sbam_api.db.repository import TenantScopedRepository


class SystemSettingsRepository(TenantScopedRepository[TenantSystemSettings]):
    model = TenantSystemSettings

    def row(self, *, for_update: bool = False) -> TenantSystemSettings | None:
        query = self._scoped()
        return self.session.scalars(query.with_for_update() if for_update else query).first()

    def current(self) -> tuple[list[SettingRow], bool]:
        """The tenant's rows and whether they are the defaults (no row yet)."""
        row = self.row()
        if row is None:
            return list(DEFAULT_SYSTEM_SETTINGS), True
        return [SettingRow.model_validate(r) for r in row.rows], False
