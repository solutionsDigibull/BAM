"""REALM fixture regressions; no HTTP, containers or credentials."""

import importlib.util
import sys
from copy import deepcopy
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.parse import unquote

import pytest

KEYCLOAK = Path(__file__).resolve().parents[3] / "compose/keycloak"


def load(path: Path, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def modules(monkeypatch: pytest.MonkeyPatch) -> tuple[ModuleType, ModuleType, ModuleType]:
    realm = load(KEYCLOAK / "email-otp/verify/realm_assurance.py", "fixture_realm")
    monkeypatch.setitem(sys.modules, "realm_assurance", realm)
    upgrade = load(KEYCLOAK / "email-otp/verify/apply_assurance.py", "fixture_upgrade")
    harden = load(KEYCLOAK / "harden_realm.py", "fixture_harden")
    return realm, upgrade, harden


def clients() -> list[dict[str, Any]]:
    return [
        {
            "id": name,
            "clientId": name,
            "protocolMappers": [],
            "attributes": {"keep": "yes"},
        }
        for name in ("sbam-admin", "sbam-fde")
    ]


class FixtureAdmin:
    """Small Keycloak admin protocol emulator, used with the actual existing flow builder."""

    def __init__(self) -> None:
        self.realm = {"browserFlow": "previous", "unrelated": True}
        self.clients = {c["id"]: c for c in clients()}
        self.flows = {"previous": {"id": "old-flow", "alias": "previous"}}
        self.executions: dict[str, list[dict[str, Any]]] = {"previous": []}
        self.configs: dict[str, dict[str, Any]] = {}
        self.writes: list[tuple[str, str]] = []

    def api(self, method: str, path: str, body: Any = None) -> Any:
        if method != "GET":
            self.writes.append((method, path))
        parts = [unquote(part) for part in path.strip("/").split("/")]
        if path == "":
            if method == "PUT":
                self.realm.update(deepcopy(body))
            return deepcopy(self.realm)
        if path.startswith("/clients?clientId="):
            name = path.split("=", 1)[1]
            return deepcopy([c for c in self.clients.values() if c["clientId"] == name])
        if parts[0] == "clients":
            if method == "PUT":
                self.clients[parts[1]] = deepcopy(body)
            return deepcopy(self.clients[parts[1]])
        if parts == ["authentication", "flows"]:
            if method == "POST":
                self.flows[body["alias"]] = {**body, "id": body["alias"]}
                self.executions[body["alias"]] = []
            return deepcopy(list(self.flows.values()))
        if parts[:2] == ["authentication", "config"]:
            return deepcopy(self.configs[parts[2]])
        if parts[:2] == ["authentication", "executions"]:
            execution = next(
                e for es in self.executions.values() for e in es if e["id"] == parts[2]
            )
            execution["authenticationConfig"] = parts[2]
            self.configs[parts[2]] = deepcopy(body)
            return None
        if parts[:2] == ["authentication", "flows"]:
            alias = parts[2]
            if parts[-1] in ("flow", "execution") and method == "POST":
                sub = body.get("alias")
                if sub:
                    self.flows[sub] = {"id": sub, "alias": sub}
                    self.executions[sub] = []
                self.executions[alias].append(
                    {
                        "id": f"{alias}-{len(self.executions[alias])}",
                        "level": 0,
                        "providerId": body.get("provider"),
                        "displayName": sub,
                        "requirement": "DISABLED",
                    }
                )
            elif method == "PUT":
                execution = next(e for e in self.executions[alias] if e["id"] == body["id"])
                execution.update(deepcopy(body))
            return deepcopy(self.executions[alias])
        raise AssertionError((method, path))


def test_realm_t01_t02_offline_policy_is_idempotent_and_preserves_unrelated(
    modules: tuple[ModuleType, ModuleType, ModuleType],
) -> None:
    configure = modules[0].configure
    realm: dict[str, Any] = {
        "clients": clients(),
        "authenticationFlows": [{"alias": "previous"}],
        "keep": True,
    }
    configure(realm, {"sbam-admin": 2, "sbam-fde": 1})
    first = deepcopy(realm)
    configure(realm, {"sbam-admin": 2, "sbam-fde": 1})
    assert realm == first
    assert realm["keep"] and realm["authenticationFlows"][0] == {"alias": "previous"}
    for client, level in zip(realm["clients"], ("2", "1"), strict=True):
        assert client["attributes"] == {
            "keep": "yes",
            "minimum.acr.value": level,
            "pkce.code.challenge.method": "S256",
        }
        assert client["directAccessGrantsEnabled"] is False
        assert client["implicitFlowEnabled"] is False
        assert client["protocolMappers"][0]["protocolMapper"] == "oidc-acr-mapper"
    assert [f["alias"] for f in realm["authenticationFlows"]][1:] == [
        "bullm-browser-otp",
        "bullm-email-assurance",
        "bullm-admin-assurance",
    ]
    assert (
        realm["authenticationFlows"][-1]["authenticationExecutions"][-1]["authenticator"]
        == "auth-otp-form"
    )


@pytest.mark.parametrize(
    "levels",
    [
        {},
        {"missing": 1},
        {"sbam-admin": 0},
        {"sbam-admin": True},
        {"sbam-fde": "1"},
        {"sbam-fde": 3},
    ],
)
def test_realm_t02_bad_policy_fails_before_mutation(
    modules: tuple[ModuleType, ModuleType, ModuleType], levels: dict[str, Any]
) -> None:
    realm: dict[str, Any] = {"clients": clients()}
    before = deepcopy(realm)
    with pytest.raises(ValueError):
        modules[0].configure(realm, levels)
    assert realm == before


def test_realm_t02_duplicate_clients_rejected_before_mutation(
    modules: tuple[ModuleType, ModuleType, ModuleType],
) -> None:
    realm: dict[str, Any] = {"clients": [*clients(), clients()[0]]}
    before = deepcopy(realm)
    with pytest.raises(ValueError, match="Duplicate"):
        modules[0].configure(realm, {"sbam-admin": 2})
    assert realm == before


def test_realm_t03_upgrade_is_idempotent_and_preserves_old_flow(
    modules: tuple[ModuleType, ModuleType, ModuleType],
) -> None:
    kc = FixtureAdmin()
    modules[1].apply(kc, modules[2])
    assert kc.realm["browserFlow"] == "bullm-browser-otp"
    assert kc.flows["previous"] == {"id": "old-flow", "alias": "previous"}
    assert kc.realm["unrelated"]
    kc.writes.clear()
    modules[1].apply(kc, modules[2])
    assert kc.writes == []


@pytest.mark.parametrize("drift", ["alias", "execution", "config"])
def test_realm_t04_conflicts_do_not_rebind_or_mutate_clients(
    modules: tuple[ModuleType, ModuleType, ModuleType], drift: str
) -> None:
    kc = FixtureAdmin()
    if drift == "alias":
        kc.flows["bullm-admin-assurance"] = {
            "id": "conflict",
            "alias": "bullm-admin-assurance",
        }
    else:
        modules[1].apply(kc, modules[2])
        kc.realm["browserFlow"] = "previous"
        if drift == "execution":
            kc.executions["bullm-email-assurance"][-1]["requirement"] = "DISABLED"
        else:
            next(iter(kc.configs.values()))["config"]["loa-condition-level"] = "99"
    kc.writes.clear()
    before = deepcopy(kc.clients)
    with pytest.raises(ValueError):
        modules[1].apply(kc, modules[2])
    assert kc.realm["browserFlow"] == "previous"
    assert kc.clients == before
    assert kc.writes == []
