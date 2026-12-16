"""Operation-owned Keycloak boundary; never legacy invite or compensating delete.

Only a trusted consumer of a committed, accepted operation may activate its target.
No DB transaction, authorization decision, workflow or automatic retry lives here.
"""

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol, TypeVar
from uuid import UUID

import httpx

from sbam_api.core.conventions import ApiError
from sbam_api.identity.keycloak_admin import _AdminApi

MARKER = "sbam_provisioning_operation"
BINDING = "sbam_provisioning_binding"
TENANT = "sbam_provisioning_tenant"
PORTAL_ROLES = {"sbam-fde", "sbam-admin", "super-admin"}
T = TypeVar("T")


class ProvisioningConflictError(Exception):
    def __init__(self) -> None:
        super().__init__("IDP_CONFLICT")


class ProvisioningUnavailableError(Exception):
    def __init__(self) -> None:
        super().__init__("IDP_UNAVAILABLE")


@dataclass(frozen=True)
class ProvisioningTarget:
    """Server-loaded immutable snapshot, not an HTTP request or approval capability."""

    marker: UUID
    email: str
    roles: tuple[str, ...]
    tenant_id: UUID | None
    organization_id: UUID | None

    def __post_init__(self) -> None:
        if (
            not self.email
            or self.email != self.email.lower()
            or any(c.isspace() or ord(c) < 32 for c in self.email)
            or "@" not in self.email
            or not self.roles
            or len(set(self.roles)) != len(self.roles)
            or not set(self.roles) <= PORTAL_ROLES
            or (self.tenant_id is not None and "super-admin" in self.roles)
            or (self.tenant_id is None) != (self.organization_id is None)
            or (self.tenant_id is None) != (self.roles == ("super-admin",))
        ):
            raise ValueError("invalid provisioning target")

    def attributes(self) -> dict[str, list[str]]:
        binding = json.dumps(
            [
                str(self.marker),
                self.email,
                sorted(self.roles),
                str(self.tenant_id),
                str(self.organization_id),
            ],
            separators=(",", ":"),
        )
        return {
            MARKER: [str(self.marker)],
            BINDING: [hashlib.sha256(binding.encode()).hexdigest()],
            TENANT: [str(self.tenant_id) if self.tenant_id else "internal"],
        }


class ProvisioningProvider(Protocol):
    def prepare(self, target: ProvisioningTarget) -> str: ...
    def activate(self, target: ProvisioningTarget, subject: str) -> None: ...
    def deliver_setup(self, target: ProvisioningTarget, subject: str) -> None: ...


def _subject(value: object) -> str:
    if not isinstance(value, str) or str(UUID(value)) != value:
        raise ValueError("invalid provider subject")
    return value


def _objects(value: object) -> list[dict[str, object]]:
    if not isinstance(value, list) or any(not isinstance(row, dict) for row in value):
        raise ValueError("invalid provider representation")
    return value


def _actions(target: ProvisioningTarget) -> list[str]:
    # Owner policy (2026-12-17): OTP enrolment is mandatory at account creation / invitation acceptance for
    # EVERY role. A normal sign-in never forces enrolment (render_realm.py `--mfa optional`), so this is the
    # only place an FDE account is enrolled.
    return ["UPDATE_PASSWORD", "CONFIGURE_TOTP"]


class KeycloakProvisioning(_AdminApi):
    @staticmethod
    def _call(call: Callable[[], T]) -> T:
        try:
            return call()
        except ProvisioningConflictError:
            raise
        except (httpx.HTTPError, ApiError, ValueError, KeyError, TypeError):
            # Never expose provider bodies, URLs, credentials or arbitrary exception strings.
            raise ProvisioningUnavailableError() from None

    def _owned(
        self, client: httpx.Client, target: ProvisioningTarget, subject: str
    ) -> dict[str, object]:
        subject = _subject(subject)
        response = client.get(f"{self.admin_url}/users/{subject}")
        response.raise_for_status()
        row = response.json()
        if not isinstance(row, dict):
            raise ValueError("invalid provider user")
        attributes = row.get("attributes")
        if (
            row.get("id") != subject
            or row.get("email") != target.email
            or row.get("username") != target.email
            or not isinstance(attributes, dict)
            or any(attributes.get(k) != v for k, v in target.attributes().items())
            or row.get("serviceAccountClientId") is not None
            or row.get("federationLink") is not None
        ):
            raise ProvisioningConflictError()
        return row

    def _organization(self, client: httpx.Client, target: ProvisioningTarget) -> None:
        if target.organization_id is None:
            return
        response = client.get(f"{self.orgs_url}/{target.organization_id}")
        response.raise_for_status()
        row = response.json()
        if (
            not isinstance(row, dict)
            or row.get("id") != str(target.organization_id)
            or row.get("alias") != str(target.tenant_id)
            or row.get("enabled") is not True
        ):
            raise ProvisioningConflictError()

    def _find(self, client: httpx.Client, target: ProvisioningTarget) -> str | None:
        response = client.get(
            f"{self.admin_url}/users",
            params={
                "email": target.email,
                "exact": "true",
                "max": 2,
                "briefRepresentation": "false",
            },
        )
        response.raise_for_status()
        rows = _objects(response.json())
        if not rows:
            return None
        if len(rows) != 1:
            raise ProvisioningConflictError()
        subject = _subject(rows[0].get("id"))
        self._owned(client, target, subject)
        return subject

    def prepare(self, target: ProvisioningTarget) -> str:
        """Reserve disabled/unverified, with no roles, org invitation or credential mail."""

        def call() -> str:
            with self._client() as client:
                self._organization(client, target)
                found = self._find(client, target)
                if found is not None:
                    return found  # Never disable a later checkpoint on a stale prepare retry.
                response = client.post(
                    f"{self.admin_url}/users",
                    json={
                        "username": target.email,
                        "email": target.email,
                        "enabled": False,
                        "emailVerified": False,
                        "attributes": target.attributes(),
                    },
                )
                if response.status_code != 409:
                    response.raise_for_status()
                # Ignore Location; reconcile success and concurrent/lost create responses alike.
                found = self._find(client, target)
                if found is None:
                    raise ProvisioningUnavailableError()
                return found

        return self._call(call)

    def _configuration(
        self, client: httpx.Client, target: ProvisioningTarget, subject: str
    ) -> tuple[set[str], set[str]]:
        roles = client.get(f"{self.admin_url}/users/{subject}/role-mappings/realm/composite")
        roles.raise_for_status()
        assigned = {str(r["name"]) for r in _objects(roles.json())} & PORTAL_ROLES
        orgs = client.get(f"{self.orgs_url}/members/{subject}/organizations", params={"max": 2})
        orgs.raise_for_status()
        organizations = {str(r["id"]) for r in _objects(orgs.json())}
        expected = {str(target.organization_id)} if target.organization_id else set()
        if assigned - set(target.roles) or organizations - expected:
            raise ProvisioningConflictError()
        return assigned, organizations

    def _ready(self, client: httpx.Client, target: ProvisioningTarget, subject: str) -> bool:
        row = self._owned(client, target, subject)
        assigned, organizations = self._configuration(client, target, subject)
        expected = {str(target.organization_id)} if target.organization_id else set()
        return (
            row.get("enabled") is True
            and row.get("emailVerified") is True
            and assigned == set(target.roles)
            and organizations == expected
        )

    def activate(self, target: ProvisioningTarget, subject: str) -> None:
        """Caller first commits acceptance/subject and revalidates live grants and lease."""

        def call() -> None:
            with self._client() as client:
                self._organization(client, target)
                row = self._owned(client, target, subject)
                assigned, organizations = self._configuration(client, target, subject)
                expected = {str(target.organization_id)} if target.organization_id else set()
                if row.get("enabled") is True:
                    if not self._ready(client, target, subject):
                        raise ProvisioningConflictError()
                    return
                if row.get("enabled") is not False:
                    raise ProvisioningConflictError()
                for role in sorted(set(target.roles) - assigned):
                    response = client.get(f"{self.admin_url}/roles/{role}")
                    response.raise_for_status()
                    representation = response.json()
                    if not isinstance(representation, dict) or representation.get("name") != role:
                        raise ValueError("invalid role representation")
                    client.post(
                        f"{self.admin_url}/users/{subject}/role-mappings/realm",
                        json=[representation],
                    ).raise_for_status()
                if expected - organizations:
                    response = client.post(
                        f"{self.orgs_url}/{target.organization_id}/members", json=subject
                    )
                    if response.status_code != 409:
                        response.raise_for_status()
                assigned, organizations = self._configuration(client, target, subject)
                if assigned != set(target.roles) or organizations != expected:
                    raise ProvisioningConflictError()
                self._owned(client, target, subject)  # Check binding again before enable.
                client.put(
                    f"{self.admin_url}/users/{subject}",
                    json={
                        "enabled": True,
                        "emailVerified": True,
                        "requiredActions": _actions(target),
                    },
                ).raise_for_status()
                if not self._ready(client, target, subject):
                    raise ProvisioningConflictError()

        self._call(call)

    def deliver_setup(self, target: ProvisioningTarget, subject: str) -> None:
        """At-least-once credential email; caller persists ACTIVE before this boundary."""

        def call() -> None:
            with self._client() as client:
                self._organization(client, target)
                if not self._ready(client, target, subject):
                    raise ProvisioningConflictError()
                client.put(
                    f"{self.admin_url}/users/{subject}/execute-actions-email", json=_actions(target)
                ).raise_for_status()

        self._call(call)
