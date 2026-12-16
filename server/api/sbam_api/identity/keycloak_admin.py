"""Keycloak organizations (E2.3) and users (E2.4), through the `sbam-api-admin` service account.

A tenant's organization has alias = tenant id (ADR 0002: the `tenant_id` claim carries the alias)
and the attribute `sbam_tenant_id`. Any Keycloak failure (down, timeout, 5xx, refused) is 503
IDP_UNAVAILABLE, so the caller rolls back and nothing half-created remains.

An invited user is created enabled with an unverified email, gets the realm roles, joins the
tenant's organization (so their token carries `tenant_id`) and is sent the execute-actions email
(set a password, verify the address). If any step after the create fails, the user is deleted.
"""

import logging
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import TypeVar

import httpx
from sbam_contracts.api import ErrorCode

from sbam_api.core.auth import idp_unavailable
from sbam_api.core.bulkhead import KEYCLOAK_ADMIN, BulkheadFullError
from sbam_api.core.conventions import ApiError

TIMEOUT_SECONDS = 5
T = TypeVar("T")
# Keycloak sends the invitation mail inside this one call, through the real SMTP relay (TLS + auth
# + a remote handshake): it routinely takes longer than 5 s. A shorter limit made the API give up,
# delete the account it had just created and report IDP_UNAVAILABLE while the mail was already
# delivered.
MAIL_TIMEOUT_SECONDS = 30
log = logging.getLogger("sbam_api.identity")


INVITE_ACTIONS = ["UPDATE_PASSWORD", "VERIFY_EMAIL"]


MAIL_FAILED_TITLE = "The invitation email could not be sent"


def invite_mail_failed() -> ApiError:
    """The account was made but Keycloak could not send the invitation (no mail server configured,
    or it refused). Not an outage of the identity provider, so it says what to fix (DIG-7)."""
    return ApiError(
        503,
        ErrorCode.IDP_UNAVAILABLE,
        MAIL_FAILED_TITLE,
        "The identity provider is reachable but cannot send mail: its mail server (SMTP) is not "
        "configured or refused the message. Nothing was created. Ask the platform administrator "
        "to configure SBAM_SMTP_* for the realm, then invite again.",
    )


def user_exists() -> ApiError:
    return ApiError(409, ErrorCode.USER_EXISTS, "A user with this email already exists")


def why_failed(exc: Exception) -> str:
    """Which Keycloak step failed and the likely config cause, for the log only. Every failure is
    the same 503 to the caller, so this is the only place an operator can tell them apart (DIG-7).
    It names the HTTP status and path, never the URL query, the body or a credential."""
    if not isinstance(exc, httpx.HTTPStatusError):
        return (
            f"{type(exc).__name__} (Keycloak unreachable or timed out: check KEYCLOAK_INTERNAL_URL)"
        )
    status, path = exc.response.status_code, exc.request.url.path
    if path.endswith("/protocol/openid-connect/token"):
        if status in (400, 401):
            hint = "token refused: check KEYCLOAK_ADMIN_CLIENT_SECRET and KEYCLOAK_ADMIN_CLIENT_ID"
        else:
            hint = "token endpoint not found: check KEYCLOAK_INTERNAL_URL (needs /realms/<realm>)"
    elif status == 403:
        hint = "service account lacks realm-management manage-users / view-users"
    elif status == 404 and "/admin/realms/" not in path:
        hint = "wrong admin path: KEYCLOAK_INTERNAL_URL must contain /realms/<realm>"
    else:
        hint = "Keycloak refused the request"
    return f"{status} {exc.request.method} {path} ({hint})"


class _AdminApi:
    def __init__(self, realm_url: str, client_id: str, client_secret: str) -> None:
        if "/realms/" not in realm_url:  # the admin URL below would silently equal the realm URL
            log.error("keycloak admin url has no /realms/ segment: check KEYCLOAK_INTERNAL_URL")
        self.token_url = f"{realm_url}/protocol/openid-connect/token"
        self.admin_url = realm_url.replace("/realms/", "/admin/realms/", 1)
        self.orgs_url = f"{self.admin_url}/organizations"
        self.client_id = client_id
        self.client_secret = client_secret

    @contextmanager
    def _client(self) -> Iterator[httpx.Client]:
        """A client for one admin operation. It holds a Keycloak bulkhead slot for the whole
        operation, so a hung Keycloak cannot take the API's thread pool; when no slot is free it
        is 503 IDP_UNAVAILABLE at once."""
        try:
            with KEYCLOAK_ADMIN.slot():
                # ponytail: a token per call; tenant creation is rare. Cache it if this gets hot.
                res = httpx.post(
                    self.token_url,
                    data={"grant_type": "client_credentials"},
                    auth=(self.client_id, self.client_secret),
                    timeout=TIMEOUT_SECONDS,
                )
                res.raise_for_status()
                token = res.json()["access_token"]
                headers = {"Authorization": f"Bearer {token}"}
                with httpx.Client(headers=headers, timeout=TIMEOUT_SECONDS) as client:
                    yield client
        except BulkheadFullError:
            raise idp_unavailable() from None


class KeycloakOrgs(_AdminApi):
    def create(self, tenant_id: uuid.UUID, name: str) -> str:
        body = {
            "name": name,
            "alias": str(tenant_id),
            "enabled": True,
            "attributes": {"sbam_tenant_id": [str(tenant_id)]},
        }
        try:
            with self._client() as client:
                res = client.post(self.orgs_url, json=body)
                res.raise_for_status()
                # 201 with Location: .../organizations/<id>
                return res.headers["location"].rstrip("/").rsplit("/", 1)[-1]
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            log.warning(
                "keycloak organization create failed: %s",
                why_failed(exc),
                extra={"reason": type(exc).__name__},
            )
            raise idp_unavailable() from None

    def delete(self, org_id: str) -> None:
        try:
            with self._client() as client:
                client.delete(f"{self.orgs_url}/{org_id}").raise_for_status()
        except (httpx.HTTPError, ApiError):
            # The tenant row is gone either way; an orphan org has no SBAM tenant, so it grants
            # nothing (its members get TENANT_MISMATCH).
            log.error("keycloak organization cleanup failed", extra={"target": org_id})


class KeycloakUsers(_AdminApi):
    def invite(self, tenant_id: uuid.UUID, org_id: str | None, email: str, roles: list[str]) -> str:
        """Create and invite the user; their Keycloak id. 409 USER_EXISTS, 503 otherwise."""
        return self._invite(tenant_id, org_id, email, roles, None)

    def invite_owned(
        self, tenant_id: uuid.UUID, org_id: str | None, email: str, roles: list[str], operation: str
    ) -> str:
        """`invite`, with the reviewed provisioning MARKER and TENANT attributes on the new
        account (the user profile declares them), so a reconciliation can PROVE which intent
        created it (`find_owned`)."""
        return self._invite(tenant_id, org_id, email, roles, operation)

    def find_owned(self, tenant_id: uuid.UUID, email: str, operation: str) -> str | None:
        """The Keycloak id of the account created for exactly this intent, else None: the email
        matches exactly, there is exactly ONE such account, and it carries this operation's MARKER
        and this tenant's TENANT. Any other shape (none, several, a different or missing marker) is
        None: nothing is ever linked or deleted on a guess."""
        from sbam_api.identity.provisioning_provider import MARKER, TENANT

        def call() -> str | None:
            with self._client() as client:
                res = client.get(
                    f"{self.admin_url}/users",
                    params={
                        "email": email,
                        "exact": "true",
                        "max": 2,
                        "briefRepresentation": "false",
                    },
                )
                res.raise_for_status()
                rows = res.json()
                if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
                    raise ValueError("invalid provider representation")
                if not rows:
                    return None
                if len(rows) != 1:  # ambiguous: never guessed, the intent stays open
                    raise ValueError("more than one provider account for the address")
                row = rows[0]
                attrs = row.get("attributes")
                if (
                    not isinstance(attrs, dict)
                    or attrs.get(MARKER) != [operation]
                    or attrs.get(TENANT) != [str(tenant_id)]
                    or row.get("email") != email
                    or row.get("serviceAccountClientId") is not None
                ):
                    return None
                found = row.get("id")
                return found if isinstance(found, str) else None

        return self._call("owned lookup", call)

    def _invite(
        self,
        tenant_id: uuid.UUID,
        org_id: str | None,
        email: str,
        roles: list[str],
        operation: str | None,
    ) -> str:
        user_id: str | None = None
        body: dict[str, object] = {"username": email, "email": email, "enabled": True}
        if operation is not None:
            from sbam_api.identity.provisioning_provider import MARKER, TENANT

            body["attributes"] = {MARKER: [operation], TENANT: [str(tenant_id)]}
        try:
            with self._client() as client:
                res = client.post(f"{self.admin_url}/users", json=body)
                if res.status_code == 409:
                    raise user_exists()
                res.raise_for_status()
                user_id = res.headers["location"].rstrip("/").rsplit("/", 1)[-1]
                self._add_roles(client, user_id, roles)
                org = org_id or self._org_by_alias(client, str(tenant_id))
                client.post(f"{self.orgs_url}/{org}/members", json=user_id).raise_for_status()
                mail = client.put(
                    f"{self.admin_url}/users/{user_id}/execute-actions-email",
                    json=INVITE_ACTIONS,
                    timeout=MAIL_TIMEOUT_SECONDS,
                )
                if mail.status_code >= 400:  # Keycloak answered: it could not send the email
                    log.warning("keycloak invite email failed", extra={"status": mail.status_code})
                    self.delete(user_id)
                    raise invite_mail_failed()
                return user_id
        except ApiError:
            raise
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            log.warning(
                "keycloak invite failed: %s", why_failed(exc), extra={"reason": type(exc).__name__}
            )
            if user_id is not None:
                self.delete(user_id)
            raise idp_unavailable() from None

    def set_roles(self, user_id: str, before: list[str], after: list[str]) -> None:
        def call() -> None:
            with self._client() as client:
                self._add_roles(client, user_id, sorted(set(after) - set(before)))
                gone = sorted(set(before) - set(after))
                if gone:
                    client.request(
                        "DELETE", self._mappings(user_id), json=self._roles(client, gone)
                    ).raise_for_status()

        self._call("role change", call)

    def set_enabled(self, user_id: str, enabled: bool) -> None:
        def call() -> None:
            with self._client() as client:
                url = f"{self.admin_url}/users/{user_id}"
                client.put(url, json={"enabled": enabled}).raise_for_status()

        self._call("enable", call)

    def logout(self, user_id: str) -> None:
        """Revoke every session (and so every refresh token) of the user."""

        def call() -> None:
            with self._client() as client:
                client.post(f"{self.admin_url}/users/{user_id}/logout").raise_for_status()

        self._call("logout", call)

    def delete(self, user_id: str) -> None:
        try:
            with self._client() as client:
                client.delete(f"{self.admin_url}/users/{user_id}").raise_for_status()
        except (httpx.HTTPError, ApiError):
            log.error("keycloak user cleanup failed", extra={"target": user_id})

    def _mappings(self, user_id: str) -> str:
        return f"{self.admin_url}/users/{user_id}/role-mappings/realm"

    def _roles(self, client: httpx.Client, names: list[str]) -> list[dict[str, object]]:
        reps = []
        for name in names:
            res = client.get(f"{self.admin_url}/roles/{name}")
            res.raise_for_status()
            reps.append(res.json())
        return reps

    def _add_roles(self, client: httpx.Client, user_id: str, names: list[str]) -> None:
        if names:
            client.post(self._mappings(user_id), json=self._roles(client, names)).raise_for_status()

    def _org_by_alias(self, client: httpx.Client, alias: str) -> str:
        # ponytail: the org list has no alias filter; a scan of 1000 covers dev-seeded tenants
        # (created before keycloak_org_id existed). API-created tenants pass their org id.
        res = client.get(self.orgs_url, params={"max": 1000, "briefRepresentation": "true"})
        res.raise_for_status()
        for org in res.json():
            if org.get("alias") == alias:
                return str(org["id"])
        raise ValueError("no organization for the tenant")

    @staticmethod
    def _call(what: str, call: Callable[[], T]) -> T:
        try:
            return call()
        except httpx.HTTPError as exc:
            log.warning(
                "keycloak user %s failed: %s",
                what,
                why_failed(exc),
                extra={"reason": type(exc).__name__},
            )
            raise idp_unavailable() from None
