"""Admin System Settings (#1235): the UI team's settings table, stored per tenant. Set by a tenant
Admin; stored and shown, never acted on."""

from sbam_api.admin_settings.router import router

__all__ = ["router"]
