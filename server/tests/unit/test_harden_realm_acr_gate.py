# ruff: noqa: E501
"""The realm-hardening ACTIVATION GATE (same class as R-F1-004 / R-F2-001): a security control that exists but is
not wired into the provisioning path is not a control. `harden_realm.py --mfa all` makes a live realm emit `acr`
(ADR 0060: acr.loa.map, the `acr` scope on the portal clients, the LoA subflows) and `--verify` is the read-only
gate: it exits 1 and lists every difference unless the realm is already hardened."""

import copy
import json
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_795_c_realm_tokens import KEYCLOAK, load

harden_realm = load(KEYCLOAK / "harden_realm.py", "harden_realm_gate")
render_realm = harden_realm.render_realm
PORTALS = render_realm.portal_client_ids()


class LiveRealm:
    """The admin REST surface of `enforce_acr`, in memory: realm attributes, client scopes and the portal clients."""

    def __init__(self, hardened: bool) -> None:
        self.realm: dict[str, Any] = {"realm": "bullm", "attributes": {}}
        self.scopes: list[dict[str, Any]] = []
        self.clients = {
            c: {"id": f"id-{c}", "clientId": c, "attributes": {}, "defaultClientScopes": ["basic"]}
            for c in PORTALS
        }
        self.writes: list[str] = []
        self.extra: list[dict[str, Any]] = []  # non-portal clients present in the realm
        if hardened:
            scratch: dict[str, Any] = {"attributes": {}, "clientScopes": [], "clients": []}
            flows, configs = render_realm.mfa_flows("all")
            render_realm.add_loa(scratch, flows, configs)
            self.realm["attributes"] = dict(scratch["attributes"])
            self.scopes = [{**scratch["clientScopes"][0], "id": "scope-acr"}]
            for c in self.clients.values():
                c["attributes"] = {
                    "acr.loa.map": render_realm.LOA_MAP,
                    "default.acr.values": "2",
                    "minimum.acr.value": "2",
                }
                c["defaultClientScopes"].append("acr")

    def api(self, method: str, path: str, body: Any = None) -> Any:
        if path == "":
            if method == "GET":
                return copy.deepcopy(self.realm)
            self.writes.append("PUT realm")
            self.realm = body
            return None
        if path == "/client-scopes":
            if method == "GET":
                return copy.deepcopy(self.scopes)
            self.writes.append("POST scope")
            self.scopes.append({**body, "id": "scope-acr"})
            return None
        if path.startswith("/clients?max="):
            return [copy.deepcopy(c) for c in [*self.clients.values(), *self.extra]]
        if path.startswith("/clients?clientId="):
            cid = path.split("=", 1)[1]
            return [copy.deepcopy(self.clients[cid])] if cid in self.clients else []
        if path.startswith("/clients/") and "/default-client-scopes/" in path:
            cid = path.split("/")[2].removeprefix("id-")
            self.writes.append(f"link acr {cid}")
            self.clients[cid]["defaultClientScopes"].append("acr")
            return None
        if path.startswith("/clients/"):
            cid = path.split("/")[2].removeprefix("id-")
            self.writes.append(f"PUT client {cid}")
            self.clients[cid] = body
            return None
        raise AssertionError(f"unexpected call {method} {path}")


def test_acr_gate_01_a_stock_realm_gets_the_loa_map_the_acr_scope_and_the_portal_clients_wired() -> (
    None
):
    kc = LiveRealm(hardened=False)
    plan = harden_realm.Plan(False)
    harden_realm.enforce_acr(kc, "all", plan)
    assert kc.realm["attributes"]["acr.loa.map"] == render_realm.LOA_MAP
    assert [s["name"] for s in kc.scopes] == ["acr"]
    for c in kc.clients.values():
        assert (
            c["attributes"]["default.acr.values"] == "2"
            and c["attributes"]["acr.loa.map"] == render_realm.LOA_MAP
        )
        assert "acr" in c["defaultClientScopes"]
    again = harden_realm.Plan(False)
    harden_realm.enforce_acr(kc, "all", again)
    assert again.steps == []  # idempotent


def test_acr_gate_02_the_dry_run_plans_but_writes_nothing() -> None:
    kc = LiveRealm(hardened=False)
    plan = harden_realm.Plan(True)
    harden_realm.enforce_acr(kc, "all", plan)
    assert plan.steps and kc.writes == []


def test_acr_gate_03_verify_fails_on_a_stock_realm_and_passes_on_a_hardened_one(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("KEYCLOAK_ADMIN_PASSWORD", "test")
    monkeypatch.delenv("SBAM_PORTAL_HOST", raising=False)
    for name in (
        "apply",
        "enforce_smtp",
        "enforce_realm_flags",
        "enforce_login_theme",
        "enforce_account_theme",
        "enforce_audit_events",
        "strip_offline_access",
    ):
        monkeypatch.setattr(
            harden_realm, name, lambda *a, **k: None
        )  # the flow/theme/events parts: tested elsewhere
    argv = ["--url", "http://kc.test", "--mfa", "all", "--blacklist-mounted", "--verify"]

    stock = LiveRealm(hardened=False)
    monkeypatch.setattr(harden_realm, "Admin", lambda *a: stock)
    assert harden_realm.main(argv) == 1
    assert stock.writes == []  # --verify changes nothing, ever
    assert "realm NOT hardened" in capsys.readouterr().err

    hardened = LiveRealm(hardened=True)
    monkeypatch.setattr(harden_realm, "Admin", lambda *a: hardened)
    assert harden_realm.main(argv) == 0


def test_acr_gate_04_verify_refuses_the_modes_that_are_not_hardened() -> None:
    for extra in (["--mfa", "off"], ["--rollback"]):
        with pytest.raises(SystemExit):
            harden_realm.main(["--url", "http://kc.test", "--verify", *extra])


def test_acr_gate_05_password_is_the_default_and_a_rendered_realm_emits_acr() -> (
    None
):
    # Blue (2026-12-17): password sign-in for everyone, the super-admin keeps a key; the MFA design
    # (`optional`, `admins`, `all`) stays available as a mode and is built on its own branch.
    assert render_realm.DEFAULT_MFA == "password"
    realm = render_realm.harden(json.loads((KEYCLOAK / "realm-bullm.json").read_text()), "all")
    assert realm["attributes"]["acr.loa.map"] == render_realm.LOA_MAP
    assert realm["browserFlow"] == render_realm.FLOW
    assert all(
        c["attributes"]["default.acr.values"] == "2"
        for c in realm["clients"]
        if c["clientId"] in PORTALS
    )


def test_acr_gate_06_an_explicit_acr_1_request_is_raised_to_2_by_the_portal_clients() -> None:
    """MFA is client-REQUESTED unless the client has a minimum: with only `default.acr.values` a portal given
    `acr_values=1` returned a password-only acr 1 token (proved live), a mandatory-MFA bypass."""
    realm = render_realm.harden(json.loads((KEYCLOAK / "realm-bullm.json").read_text()), "all")
    for client in realm["clients"]:
        if client["clientId"] in PORTALS:
            assert client["attributes"]["minimum.acr.value"] == "2"
    kc = LiveRealm(hardened=False)
    harden_realm.enforce_acr(kc, "all", harden_realm.Plan(False))
    assert all(c["attributes"]["minimum.acr.value"] == "2" for c in kc.clients.values())


def test_acr_gate_07_verify_names_a_non_portal_login_client_unless_a_local_rehearsal_allows_it(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("KEYCLOAK_ADMIN_PASSWORD", "test")
    monkeypatch.delenv("SBAM_PORTAL_HOST", raising=False)
    for name in (
        "apply",
        "enforce_smtp",
        "enforce_realm_flags",
        "enforce_login_theme",
        "enforce_account_theme",
        "enforce_audit_events",
        "strip_offline_access",
    ):
        monkeypatch.setattr(harden_realm, name, lambda *a, **k: None)
    live = LiveRealm(hardened=True)
    live.extra = [
        {
            "clientId": "sbam-swagger",
            "standardFlowEnabled": True,
            "directAccessGrantsEnabled": False,
        },
        {"clientId": "realm-management", "standardFlowEnabled": True},  # Keycloak's own
        {
            "clientId": "sbam-api-admin",
            "standardFlowEnabled": False,
            "serviceAccountsEnabled": True,
        },  # no user login
    ]
    monkeypatch.setattr(harden_realm, "Admin", lambda *a: live)
    argv = ["--url", "http://kc.test", "--mfa", "all", "--blacklist-mounted", "--verify"]
    assert harden_realm.main(argv) == 1
    assert "'sbam-swagger'" in capsys.readouterr().out
    assert harden_realm.main([*argv, "--allow-login-client", "sbam-swagger"]) == 0
    # a direct-grant (ROPC) client skips the browser flow entirely: flagged even when it is not "login capable" by redirect
    live.extra = [
        {"clientId": "ropc-app", "standardFlowEnabled": False, "directAccessGrantsEnabled": True}
    ]
    assert harden_realm.main(argv) == 1 and "'ropc-app'" in capsys.readouterr().out
    # and a PORTAL client that enables a direct grant is just as bad
    live.extra = []
    live.clients[PORTALS[0]]["directAccessGrantsEnabled"] = True
    assert harden_realm.main(argv) == 1 and f"'{PORTALS[0]}'" in capsys.readouterr().out


def test_sync_web_clients_sets_post_logout_uris_from_the_portal_origin() -> None:
    """A hosted realm keeps the dev `localhost` post-logout URI unless harden is given the portal origin
    (live: Admin logout failed with invalid_redirect_uri). sync_web_clients must set all three URI fields."""
    origin = "https://bam.example.com"
    wanted = render_realm.web_client_uris(origin)
    clients = {
        cid: {
            "id": f"id-{cid}",
            "clientId": cid,
            "redirectUris": ["http://localhost:3000/*"],
            "webOrigins": ["http://localhost:3000"],
            "attributes": {"post.logout.redirect.uris": "http://localhost:3000/login"},
        }
        for cid in wanted
    }
    puts: dict[str, dict] = {}

    class FakeAdmin:
        def api(self, method: str, path: str, body: object = None) -> object:
            if method == "GET":
                cid = path.split("clientId=")[1]
                return [clients[cid]]
            puts[path.rsplit("/", 1)[1]] = body  # type: ignore[assignment]
            return None

    plan = harden_realm.Plan(False)
    harden_realm.sync_web_clients(FakeAdmin(), origin, plan)  # type: ignore[arg-type]
    for cid, want in wanted.items():
        sent = puts[f"id-{cid}"]
        assert sent["attributes"]["post.logout.redirect.uris"] == want["postLogout"]
        assert sent["redirectUris"] == want["redirectUris"]
        assert "localhost" not in str(sent["attributes"]["post.logout.redirect.uris"])
