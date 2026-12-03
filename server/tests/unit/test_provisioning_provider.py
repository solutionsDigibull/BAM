"""PROVIDER: synthetic HTTP reconciliation, ownership and silent reservation (#1380)."""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from typing import Any
from uuid import uuid4

import httpx
import pytest
from sbam_api.identity.provisioning_provider import (
    BINDING,
    MARKER,
    TENANT,
    KeycloakProvisioning,
    ProvisioningConflictError,
    ProvisioningTarget,
    ProvisioningUnavailableError,
)


class World(KeycloakProvisioning):
    def __init__(self, target: ProvisioningTarget) -> None:
        super().__init__("https://idp.example.test/realms/test", "unused", "synthetic-test-only")
        self.target = target
        self.subject = str(uuid4())
        self.user: dict[str, Any] | None = None
        self.requests: list[httpx.Request] = []
        self.roles: set[str] = set()
        self.organizations: set[str] = set()
        self.fail: tuple[str, str, int] | None = None
        self.lost_create = False
        self.lost_enable = False
        self.create_conflict = False
        self.duplicates = False
        self.bad_organization = False
        self.bad_roles = False
        self.malformed_users = False

    @contextmanager
    def _client(self) -> Iterator[httpx.Client]:
        with httpx.Client(transport=httpx.MockTransport(self.handle)) as client:
            yield client

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path.removeprefix("/admin/realms/test")
        method = request.method
        if self.fail and (method, path) == self.fail[:2]:
            return httpx.Response(self.fail[2], text="synthetic-sensitive-provider-body")
        if path == f"/organizations/{self.target.organization_id}":
            return httpx.Response(
                200,
                json={
                    "id": str(self.target.organization_id),
                    "alias": str(uuid4()) if self.bad_organization else str(self.target.tenant_id),
                    "enabled": True,
                },
            )
        if path == "/users":
            if method == "GET":
                assert request.url.params["exact"] == "true"
                assert request.url.params["email"] == self.target.email
                assert request.url.params["max"] == "2"
                rows = [self.user] if self.user else []
                return httpx.Response(
                    200, json={} if self.malformed_users else rows * (2 if self.duplicates else 1)
                )
            self.user = {"id": self.subject, **json.loads(request.content)}
            if self.lost_create:
                self.lost_create = False
                raise httpx.ReadTimeout("synthetic-sensitive-timeout")
            return httpx.Response(
                409 if self.create_conflict else 201,
                headers={"location": "https://untrusted.example.test/steal"},
            )
        if path == f"/users/{self.subject}":
            if method == "GET":
                return httpx.Response(200, json=self.user)
            assert self.user is not None
            self.user.update(json.loads(request.content))
            if self.lost_enable:
                self.lost_enable = False
                raise httpx.ReadTimeout("synthetic-sensitive-timeout")
            return httpx.Response(204)
        if path in {
            f"/users/{self.subject}/role-mappings/realm",
            f"/users/{self.subject}/role-mappings/realm/composite",
        }:
            if method == "GET":
                return httpx.Response(200, json=[{"name": r} for r in self.roles])
            self.roles.update(r["name"] for r in json.loads(request.content))
            return httpx.Response(204)
        if path.startswith("/roles/"):
            return httpx.Response(
                200,
                json={
                    "name": "wrong" if self.bad_roles else path.rsplit("/", 1)[-1],
                    "id": "role-id",
                },
            )
        if path == f"/organizations/members/{self.subject}/organizations":
            return httpx.Response(200, json=[{"id": o} for o in self.organizations])
        if path == f"/organizations/{self.target.organization_id}/members":
            assert json.loads(request.content) == self.subject
            self.organizations.add(str(self.target.organization_id))
            return httpx.Response(204)
        if path == f"/users/{self.subject}/execute-actions-email":
            return httpx.Response(204)
        raise AssertionError(f"unexpected fixture request {method} {path}")

    def writes(self) -> list[httpx.Request]:
        return [r for r in self.requests if r.method != "GET"]


@pytest.fixture
def target() -> ProvisioningTarget:
    return ProvisioningTarget(uuid4(), "recipient@example.test", ("sbam-fde",), uuid4(), uuid4())


@pytest.mark.parametrize("lost", [False, True])
def test_provider_t01_prepare_is_silent_disabled_and_reconciles_lost_response(
    target: ProvisioningTarget, lost: bool
) -> None:
    world = World(target)
    world.lost_create = lost
    if lost:
        with pytest.raises(ProvisioningUnavailableError, match=r"^IDP_UNAVAILABLE$"):
            world.prepare(target)
    assert world.prepare(target) == world.subject
    assert world.prepare(target) == world.subject
    assert world.user is not None and world.user["enabled"] is False
    assert world.user["emailVerified"] is False
    assert len(world.writes()) == 1
    assert world.writes()[0].url.path.endswith("/users")
    assert not world.roles and not world.organizations
    assert all(r.url.host == "idp.example.test" for r in world.requests)


def test_provider_t02_concurrent_create_conflict_reconciles_only_owned_user(
    target: ProvisioningTarget,
) -> None:
    world = World(target)
    world.create_conflict = True
    assert world.prepare(target) == world.subject


@pytest.mark.parametrize(
    "field",
    [
        "marker",
        "binding",
        "tenant",
        "email",
        "username",
        "id",
        "serviceAccountClientId",
        "federationLink",
    ],
)
@pytest.mark.parametrize("operation", ["prepare", "activate", "deliver_setup"])
def test_provider_t03_mismatch_never_writes(
    target: ProvisioningTarget, field: str, operation: str
) -> None:
    world = World(target)
    world.prepare(target)
    assert world.user is not None
    if field in {"marker", "binding", "tenant"}:
        world.user["attributes"][
            {"marker": MARKER, "binding": BINDING, "tenant": TENANT}[field]
        ] = ["wrong"]
    else:
        world.user[field] = "wrong"
    world.requests.clear()
    with pytest.raises((ProvisioningConflictError, ProvisioningUnavailableError)):
        (
            getattr(world, operation)(target, world.subject)
            if operation != "prepare"
            else world.prepare(target)
        )
    assert not world.writes()


@pytest.mark.parametrize(
    "roles", [("sbam-fde",), ("sbam-admin",), ("sbam-admin", "sbam-fde"), ("super-admin",)]
)
def test_provider_t04_enable_last_setup_separate_and_retries_idempotent(
    target: ProvisioningTarget, roles: tuple[str, ...]
) -> None:
    if roles == ("super-admin",):
        target = replace(target, tenant_id=None, organization_id=None, roles=roles)
    else:
        target = replace(target, roles=roles)
    world = World(target)
    subject = world.prepare(target)
    world.activate(target, subject)
    assert world.user is not None and world.user["enabled"] is True
    assert world.user["emailVerified"] is True
    expected_actions = ["UPDATE_PASSWORD"] + (["CONFIGURE_TOTP"] if roles != ("sbam-fde",) else [])
    assert world.user["requiredActions"] == expected_actions
    assert world.writes()[-1].url.path.endswith(subject)
    before = len(world.writes())
    assert world.prepare(target) == subject
    world.activate(target, subject)
    assert len(world.writes()) == before
    world.deliver_setup(target, subject)
    assert world.writes()[-1].url.path.endswith("/execute-actions-email")
    assert json.loads(world.writes()[-1].content) == expected_actions


def test_provider_t05_lost_enable_response_reconciles_without_disable(
    target: ProvisioningTarget,
) -> None:
    world = World(target)
    subject = world.prepare(target)
    world.lost_enable = True
    with pytest.raises(ProvisioningUnavailableError):
        world.activate(target, subject)
    world.activate(target, subject)
    enables = [r for r in world.writes() if r.method == "PUT"]
    assert len(enables) == 1
    assert json.loads(enables[0].content)["enabled"] is True


@pytest.mark.parametrize(
    "failure",
    ["roles", "organization", "wrong_tenant", "foreign_org", "foreign_role", "malformed_role"],
)
def test_provider_t06_configuration_failure_never_enables_or_sends(
    target: ProvisioningTarget, failure: str
) -> None:
    world = World(target)
    subject = world.prepare(target)
    world.requests.clear()
    if failure == "roles":
        world.fail = ("POST", f"/users/{subject}/role-mappings/realm", 503)
    elif failure == "organization":
        world.fail = ("POST", f"/organizations/{target.organization_id}/members", 503)
    elif failure == "wrong_tenant":
        world.bad_organization = True
    elif failure == "foreign_org":
        world.organizations.add(str(uuid4()))
    elif failure == "foreign_role":
        world.roles.add("super-admin")
    else:
        world.bad_roles = True
    with pytest.raises((ProvisioningConflictError, ProvisioningUnavailableError)):
        world.activate(target, subject)
    assert not [r for r in world.writes() if r.method == "PUT"]
    assert world.user is not None and world.user["enabled"] is False


@pytest.mark.parametrize("condition", ["disabled", "unverified", "roles", "org"])
def test_provider_t07_setup_requires_verified_active_complete_binding(
    target: ProvisioningTarget, condition: str
) -> None:
    world = World(target)
    subject = world.prepare(target)
    world.activate(target, subject)
    assert world.user is not None
    if condition == "disabled":
        world.user["enabled"] = False
    elif condition == "unverified":
        world.user["emailVerified"] = False
    elif condition == "roles":
        world.roles.clear()
    else:
        world.organizations.clear()
    world.requests.clear()
    with pytest.raises(ProvisioningConflictError):
        world.deliver_setup(target, subject)
    assert not world.writes()


@pytest.mark.parametrize("code", [302, 400, 401, 403, 500, 503])
def test_provider_t08_remote_errors_are_fixed_and_no_credential_or_body_exposed(
    target: ProvisioningTarget, code: int
) -> None:
    world = World(target)
    world.fail = ("GET", "/users", code)
    with pytest.raises(ProvisioningUnavailableError) as caught:
        world.prepare(target)
    assert str(caught.value) == "IDP_UNAVAILABLE"
    assert "synthetic-sensitive" not in repr(caught.value)
    assert not world.writes()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"roles": ()},
        {"roles": ("super-admin",)},
        {"roles": ("super-admin", "sbam-admin")},
        {"organization_id": None},
        {"tenant_id": None},
        {"email": "Upper@example.test"},
        {"email": "bad\r\n@example.test"},
    ],
)
def test_provider_t09_invalid_target_rejected_before_http(
    target: ProvisioningTarget, kwargs: dict[str, Any]
) -> None:
    with pytest.raises(ValueError):
        replace(target, **kwargs)


@pytest.mark.parametrize("malformed", [False, True])
def test_provider_t10_ambiguous_or_malformed_lookup_is_not_adopted(
    target: ProvisioningTarget, malformed: bool
) -> None:
    world = World(target)
    world.prepare(target)
    world.requests.clear()
    world.malformed_users = malformed
    world.duplicates = not malformed
    with pytest.raises((ProvisioningConflictError, ProvisioningUnavailableError)):
        world.prepare(target)
    assert not world.writes()
