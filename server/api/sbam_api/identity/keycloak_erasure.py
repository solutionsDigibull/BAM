"""Delete an identity-provider account for erasure, reporting the real outcome (audit R8)."""

from __future__ import annotations

import logging

import httpx

from sbam_api.core.conventions import ApiError
from sbam_api.identity.keycloak_admin import TIMEOUT_SECONDS, _AdminApi

log = logging.getLogger("sbam_api.erasure")


class KeycloakAccounts(_AdminApi):
    def delete_account(self, keycloak_sub: str) -> bool:
        """True when the account is gone (deleted now, or already absent: 404). Never silent: a
        failure raises, so the operator knows the account still exists."""
        try:
            with self._client() as client:
                res = client.delete(
                    f"{self.admin_url}/users/{keycloak_sub}", timeout=TIMEOUT_SECONDS
                )
                if res.status_code == 404:
                    return True
                res.raise_for_status()
                return True
        except (httpx.HTTPError, ApiError):
            log.error("keycloak account delete failed", extra={"target": keycloak_sub})
            raise
