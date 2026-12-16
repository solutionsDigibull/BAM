"""#795 phase C1, items 7 and 11: the realm sets verifyEmail and resetPasswordAllowed explicitly,
and the portal clients never get offline tokens, on a fresh realm (the realm file, rendered for a
deploy) and on an existing one (harden_realm.py, re-run safe)."""

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[3]
KEYCLOAK = REPO / "compose" / "keycloak"
PORTALS = ("sbam-admin", "sbam-fde")
DEPLOYED = "https://portal.example.com"


def load(path: Path, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


render_realm = load(KEYCLOAK / "render_realm.py", "render_realm")
harden_realm = load(KEYCLOAK / "harden_realm.py", "harden_realm")
REALM_TEXT = (KEYCLOAK / "realm-bullm.json").read_text(encoding="utf-8")


class FakeAdmin:
    """The admin REST calls of enforce_realm_flags and strip_offline_access, in memory. `realm` is
    an existing realm as Keycloak left it; `scopes` the portal clients' linked client scopes."""

    def __init__(self, realm: dict[str, Any], offline: tuple[str, ...] = ()) -> None:
        self.realm = realm
        self.scopes = {
            (cid, kind): [{"id": f"{kind}-basic", "name": "basic"}]
            + ([{"id": f"{cid}-{kind}-off", "name": "offline_access"}] if kind in offline else [])
            for cid in PORTALS
            for kind in ("default", "optional")
        }
        self.writes: list[str] = []

    def login_themes(self) -> set[str]:
        return {"keycloak.v2", "bullm"}  # the BuLLM theme is mounted (#1477)

    def account_themes(self) -> set[str]:
        return {"keycloak.v3", "bullm"}  # the BuLLM theme is mounted (accountTheme)

    def api(self, method: str, path: str, body: Any = None) -> Any:
        if path == "":
            if method == "GET":
                return json.loads(json.dumps(self.realm))
            self.writes.append("PUT realm")
            self.realm = body
            return None
        if path == "/events/config":  # a realm that records every event type: nothing to add
            return {"enabledEventTypes": []}
        if path.startswith("/clients?clientId="):
            cid = path.split("=", 1)[1]
            return [{"id": cid, "clientId": cid}] if cid in PORTALS else []
        _, _, cid, scope_path, *rest = path.split("/")
        kind = scope_path.removesuffix("-client-scopes")
        if method == "GET":
            return list(self.scopes[(cid, kind)])
        assert method == "DELETE"
        self.writes.append(path)
        self.scopes[(cid, kind)] = [s for s in self.scopes[(cid, kind)] if s["id"] != rest[0]]
        return None


def offline_linked(kc: FakeAdmin) -> list[tuple[str, str]]:
    return [k for k, v in kc.scopes.items() if any(s["name"] == "offline_access" for s in v)]


# --- item 7: verifyEmail / resetPasswordAllowed ---------------------------------------------------


def test_795_c_t01_the_realm_file_sets_both_flags_explicitly_and_a_fresh_deploy_keeps_them() -> (
    None
):
    raw = json.loads(REALM_TEXT)
    # Invites carry their own VERIFY_EMAIL + UPDATE_PASSWORD actions (INVITE_ACTIONS).
    # Self-service reset is on where there is a mail server (#795 item 8; dev has no mail
    # server, so keycloak-seed turns it off there); a deployed realm without SBAM_SMTP_HOST
    # gets it off (test_795_c_t14).
    assert raw["verifyEmail"] is False
    assert raw["resetPasswordAllowed"] is True
    assert render_realm.realm_flags() == {"verifyEmail": False, "resetPasswordAllowed": True}
    rendered = json.loads(render_realm.render(REALM_TEXT, DEPLOYED))
    assert (rendered["verifyEmail"], rendered["resetPasswordAllowed"]) == (False, False)


@pytest.mark.parametrize(
    "existing",
    [{"realm": "bullm"}, {"realm": "bullm", "verifyEmail": True, "resetPasswordAllowed": True}],
    ids=["keycloak-defaults", "drifted"],
)
def test_795_c_t02_harden_sets_the_flags_on_an_existing_realm_once(
    existing: dict[str, Any],
) -> None:
    kc = FakeAdmin({**existing, "passwordPolicy": "length(12)"})
    plan = harden_realm.Plan(dry_run=False)

    harden_realm.enforce_realm_flags(kc, plan)

    assert (kc.realm["verifyEmail"], kc.realm["resetPasswordAllowed"]) == (False, False)
    assert kc.realm["passwordPolicy"] == "length(12)"  # the rest of the realm is kept
    assert kc.writes == ["PUT realm"]
    again = harden_realm.Plan(dry_run=False)
    harden_realm.enforce_realm_flags(kc, again)  # a re-run finds it as wanted
    assert again.steps == [] and kc.writes == ["PUT realm"]


def test_795_c_t03_dry_run_reports_the_flags_and_changes_nothing() -> None:
    kc = FakeAdmin({"realm": "bullm", "verifyEmail": True})
    plan = harden_realm.Plan(dry_run=True)
    harden_realm.enforce_realm_flags(kc, plan)
    assert plan.steps == ["set verifyEmail=false, resetPasswordAllowed=false"]
    assert kc.writes == []


# --- item 11: no offline tokens for the portal clients --------------------------------------------


def test_795_c_t04_a_fresh_realm_gives_the_portal_clients_no_offline_access() -> None:
    for text in (REALM_TEXT, render_realm.render(REALM_TEXT, DEPLOYED)):
        clients = {c["clientId"]: c for c in json.loads(text)["clients"]}
        assert sorted(clients) == list(PORTALS) == render_realm.portal_client_ids()
        for client in clients.values():
            # Both lists set (even empty), so Keycloak's realm defaults are not added at import.
            assert "offline_access" not in client["defaultClientScopes"]
            assert client["optionalClientScopes"] == []


@pytest.mark.parametrize("offline", [("default",), ("optional",), ("default", "optional")])
def test_795_c_t05_harden_removes_offline_access_from_an_existing_realm_once(
    offline: tuple[str, ...],
) -> None:
    kc = FakeAdmin({"realm": "bullm"}, offline=offline)
    plan = harden_realm.Plan(dry_run=False)

    harden_realm.strip_offline_access(kc, plan)

    assert offline_linked(kc) == []
    assert len(kc.writes) == 2 * len(offline)  # both portal clients
    assert all(s["name"] == "basic" for v in kc.scopes.values() for s in v)  # others kept
    again = harden_realm.Plan(dry_run=False)
    harden_realm.strip_offline_access(kc, again)
    assert again.steps == []


def test_795_c_t06_main_runs_both_steps_but_rollback_leaves_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kc = FakeAdmin({"realm": "bullm"}, offline=("optional",))
    monkeypatch.setattr(harden_realm, "Admin", lambda *a: kc)
    monkeypatch.setattr(harden_realm, "apply", lambda *a: None)  # the MFA part is tested elsewhere
    monkeypatch.setattr(
        harden_realm, "enforce_acr", lambda *a: None
    )  # tests/unit/test_harden_realm_acr_gate.py
    monkeypatch.setenv("KEYCLOAK_ADMIN_PASSWORD", "test")
    monkeypatch.delenv("SBAM_PORTAL_HOST", raising=False)

    assert harden_realm.main(["--url", "http://kc.test", "--rollback"]) == 0
    assert kc.writes == []

    assert harden_realm.main(["--url", "http://kc.test", "--blacklist-mounted"]) == 0
    assert kc.realm["verifyEmail"] is False and offline_linked(kc) == []
