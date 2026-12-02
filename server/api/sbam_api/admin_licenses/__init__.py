"""Admin License & Payments (#1246): the UI team's licenses table, stored per tenant. Set by a
tenant Admin; a record only, never billed or acted on."""

from sbam_api.admin_licenses.router import router

__all__ = ["router"]
