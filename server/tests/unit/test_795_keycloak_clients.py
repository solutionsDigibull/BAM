"""#795 items 1 and 5: the portal clients' redirect URIs follow the current origin on every run.

The realm file is imported once (`Import skipped` afterwards), so a changed WEB_PORT (local) or
SBAM_PORTAL_HOST (deployed) left the clients on the old origin and sign-in failed with
`Invalid parameter: redirect_uri`. seed.sh (local) and harden_realm.py (deployed) now set the URIs
each run, both from the realm file's own URIs (render_realm.web_client_uris).
"""

import importlib.util
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[3]
KEYCLOAK = REPO / "compose" / "keycloak"


def load(path: Path, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses resolve their module through sys.modules
    spec.loader.exec_module(module)
    return module


render_realm = load(KEYCLOAK / "render_realm.py", "render_realm")
harden_realm = load(KEYCLOAK / "harden_realm.py", "harden_realm")
lint = load(REPO / "scripts" / "compose_lint.py", "compose_lint")

LOCAL = "http://localhost:3100"
DEPLOYED = "https://portal.example.com"


def expected(origin: str) -> dict[str, dict[str, Any]]:
    return {
        f"sbam-{p}": {
            "redirectUris": [f"{origin}/api/auth/callback/keycloak-{p}"],
            "webOrigins": [origin],
            "postLogout": f"{origin}/login-{p}",
        }
        for p in ("admin", "fde")
    }


# --- the URI computation -------------------------------------------------------------------


@pytest.mark.parametrize("origin", [LOCAL, DEPLOYED, DEPLOYED + "/"])
def test_795_web_client_uris_for_an_origin(origin: str) -> None:
    assert render_realm.web_client_uris(origin) == expected(origin.rstrip("/"))


def test_795_the_callbacks_are_the_auth_js_provider_ids() -> None:
    """Auth.js calls back on /api/auth/callback/<provider id>: the ids the clients allow."""
    auth = (REPO / "client" / "src" / "auth.ts").read_text(encoding="utf-8")
    for p in ("admin", "fde"):
        assert f'"keycloak-{p}"' in auth or f"'keycloak-{p}'" in auth


def test_795_auth_url_and_the_realm_origin_follow_the_same_web_port() -> None:
    """compose.yaml's AUTH_URL and the realm file's origin are the same localhost:WEB_PORT."""
    compose = (REPO / "compose" / "compose.yaml").read_text(encoding="utf-8")
    auth_url = re.search(r"AUTH_URL: (\S+)", compose)
    assert auth_url
    as_set = auth_url.group(1).replace("${WEB_PORT:-3000}", "3100")
    assert as_set == LOCAL
    assert render_realm.LOCAL_ORIGIN.replace("${WEB_PORT:3000}", "3100") == LOCAL


# --- deployed: harden_realm.py --origin ------------------------------------------------------


class FakeAdmin:
    """The two admin REST calls sync_web_clients makes, on an in-memory realm."""

    def __init__(self, origin: str, clients: tuple[str, ...] = ("sbam-admin", "sbam-fde")) -> None:
        stale = render_realm.web_client_uris(origin)
        self.clients = {
            cid: {
                "id": f"id-{cid}",
                "clientId": cid,
                "publicClient": True,
                "redirectUris": stale[cid]["redirectUris"],
                "webOrigins": stale[cid]["webOrigins"],
                "attributes": {
                    "post.logout.redirect.uris": stale[cid]["postLogout"],
                    "pkce.code.challenge.method": "S256",
                },
            }
            for cid in clients
        }
        self.puts: list[str] = []

    def api(self, method: str, path: str, body: Any = None) -> Any:
        if method == "GET":
            cid = path.split("clientId=")[1]
            return [json.loads(json.dumps(self.clients[cid]))] if cid in self.clients else []
        assert method == "PUT"
        self.puts.append(path)
        self.clients[body["clientId"]] = body
        return None


def test_795_harden_sets_the_new_origin_and_keeps_the_rest() -> None:
    kc = FakeAdmin("https://old.example.com")
    plan = harden_realm.Plan(dry_run=False)

    harden_realm.sync_web_clients(kc, DEPLOYED, plan)

    assert kc.puts == ["/clients/id-sbam-admin", "/clients/id-sbam-fde"]
    for cid, want in expected(DEPLOYED).items():
        got = kc.clients[cid]
        assert got["redirectUris"] == want["redirectUris"]
        assert got["webOrigins"] == want["webOrigins"]
        assert got["attributes"]["post.logout.redirect.uris"] == want["postLogout"]
        assert got["attributes"]["pkce.code.challenge.method"] == "S256"  # untouched
        assert got["publicClient"] is True


def test_795_harden_is_idempotent_and_dry_run_changes_nothing() -> None:
    kc = FakeAdmin(DEPLOYED)
    plan = harden_realm.Plan(dry_run=False)
    harden_realm.sync_web_clients(kc, DEPLOYED, plan)
    assert kc.puts == [] and plan.steps == []

    stale = FakeAdmin("https://old.example.com")
    dry = harden_realm.Plan(dry_run=True)
    harden_realm.sync_web_clients(stale, DEPLOYED, dry)
    assert stale.puts == [] and len(dry.steps) == 2


def test_795_harden_refuses_a_realm_without_the_client() -> None:
    with pytest.raises(harden_realm.KeycloakError, match="sbam-fde"):
        harden_realm.sync_web_clients(
            FakeAdmin(DEPLOYED, ("sbam-admin",)), DEPLOYED, harden_realm.Plan(False)
        )


@pytest.mark.parametrize(
    "origin", ["http://portal.example.com", "https://localhost", "https://a/b"]
)
def test_795_harden_refuses_a_bad_origin(origin: str) -> None:
    assert harden_realm.main(["--url", "http://kc", "--blacklist-mounted", "--origin", origin]) == 2


# --- local: seed.sh ensure_web_clients -------------------------------------------------------

# On a Windows host `bash` is WSL bash, which cannot run these Windows paths: Linux CI runs it.
needs_bash = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("bash") is None, reason="needs bash on a Linux host"
)


@needs_bash
def test_795_seed_sets_the_web_port_uris(tmp_path: Path) -> None:
    """The seed's kcadm calls set exactly render_realm.web_client_uris for localhost:WEB_PORT."""
    log = tmp_path / "calls.log"
    kcadm = tmp_path / "kcadm.sh"
    kcadm.write_text(  # answers a client lookup with an id; logs every argument on its own line
        f"#!/bin/bash\nprintf '%s\\n' \"$@\" '--' >> '{log}'\n"
        'if [ "$1" = get ] && [ "$2" = clients ]; then echo "id-${4#clientId=}"; fi\n',
        "utf-8",
    )
    kcadm.chmod(0o755)
    env = {
        "KCADM": str(kcadm),
        "KEYCLOAK_ADMIN_PASSWORD": "admin",
        "SEED_USER_PASSWORD": "pw",
        "WEB_PORT": "3100",
        "SEED_FORCE": "1",
        "PATH": "/usr/bin:/bin",
    }
    subprocess.run(  # noqa: S603 - fixed argv
        ["bash", str(KEYCLOAK / "seed.sh")],  # noqa: S607
        env=env,
        capture_output=True,
        check=False,
    )
    calls = [c.strip("\n").split("\n") for c in log.read_text("utf-8").split("--\n") if c]
    got: dict[str, dict[str, Any]] = {}
    for args in calls:
        if args[:2] in (
            ["update", "clients/id-sbam-admin"],
            ["update", "clients/id-sbam-fde"],
        ):
            sets = dict(a.split("=", 1) for a in args[args.index("-s") :] if a != "-s")
            got[args[1].removeprefix("clients/id-")] = {
                "redirectUris": json.loads(sets["redirectUris"]),
                "webOrigins": json.loads(sets["webOrigins"]),
                "postLogout": sets['attributes."post.logout.redirect.uris"'],
            }
    assert got == render_realm.web_client_uris(LOCAL)


# --- compose_lint R10 ------------------------------------------------------------------------


def services(auth_url: str, host: str, realm_file: Path | None = None) -> dict[str, Any]:
    volumes = (
        [
            {
                "source": str(realm_file),
                "target": "/opt/keycloak/data/import/realm-bullm.json",
            }
        ]
        if realm_file
        else []
    )
    return {
        "sbam-web": {"environment": {"AUTH_URL": auth_url}},
        "proxy": {"environment": {"SBAM_PORTAL_HOST": host}},
        "keycloak": {"volumes": volumes},
    }


def r10(found: list[Any]) -> list[str]:
    return [str(f) for f in found if f.rule == "R10"]


def rendered(tmp_path: Path, origin: str) -> Path:
    text = (KEYCLOAK / "realm-bullm.json").read_text(encoding="utf-8")
    out = tmp_path / "realm-bullm.json"
    out.write_text(render_realm.render(text, origin), encoding="utf-8")
    return out


def test_795_lint_passes_when_auth_url_and_realm_agree(tmp_path: Path) -> None:
    cfg = services(DEPLOYED, "portal.example.com", rendered(tmp_path, DEPLOYED))
    assert r10(lint._sign_in_rules(cfg)) == []


def test_795_lint_fails_when_auth_url_is_not_the_portal_host() -> None:
    found = r10(lint._sign_in_rules(services(DEPLOYED, "other.example.com")))
    assert len(found) == 1 and "AUTH_URL" in found[0]


def test_795_lint_fails_when_the_realm_was_rendered_for_another_host(
    tmp_path: Path,
) -> None:
    cfg = services(DEPLOYED, "portal.example.com", rendered(tmp_path, "https://old.example.com"))
    found = r10(lint._sign_in_rules(cfg))
    assert len(found) == 2 and all("re-render" in f for f in found)


def test_795_lint_skips_a_realm_file_it_cannot_read(tmp_path: Path) -> None:
    cfg = services(DEPLOYED, "portal.example.com", tmp_path / "missing.json")
    assert r10(lint._sign_in_rules(cfg)) == []
