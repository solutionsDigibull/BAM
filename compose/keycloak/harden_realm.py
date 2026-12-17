#!/usr/bin/env python3
"""Apply the deployed sign-in hardening to a realm that already exists (A-18d, #543).

`--import-realm` skips a realm that exists, so the password policy, the TOTP flow and the marker
role that `render_realm.py` writes reach a running staging or production realm only through
this script.
It uses the same definitions (`render_realm.harden`'s pieces: `PASSWORD_POLICY`, `mfa_flows`,
`MFA_ROLE`), so there is no second copy to drift, and it only talks to the Keycloak admin REST API.

    KEYCLOAK_ADMIN_PASSWORD=... python compose/keycloak/harden_realm.py \\
        --url http://localhost:8080 --blacklist-mounted [--mfa admins|all|off] [--dry-run] \\
        [--origin https://portal.example.com] [--webauthn-uv]
    ... --rollback          # back to Keycloak's own browser flow, no policy, no marker role

* Idempotent: a second run finds the realm as wanted and changes nothing. A different `--mfa`
  rebuilds the `browser-mfa` flows. `--dry-run` prints what would change and changes nothing.
* The password policy names `common-passwords.txt`, which Keycloak reads from its own
  `data/password-blacklists/`: compose.deploy.yaml mounts it. A policy that names a missing file
  rejects every password change, so the script will not apply the policy unless you say the file
  is there (`--blacklist-mounted`).
* Order matters: the `browser-mfa` flows are built and checked first and only then bound as the
  realm's browser flow, so a failure half way never leaves the realm on a half-built flow.
* `--origin` (default `https://$SBAM_PORTAL_HOST`) also sets the portal clients' redirect URIs,
  web origins and post-logout URIs to that origin (#795), so a changed host keeps sign-in working.
* The mail server (#795 item 8) comes from SBAM_SMTP_* (compose/.env.example); its password from
  SBAM_SMTP_PASSWORD, which Keycloak never returns, so a changed password is only sent with
  `--smtp-password-changed` (or when the realm has none yet). Without SBAM_SMTP_HOST no mail server
  is set and self-service password reset is turned off (said on stderr).
* `verifyEmail` and `resetPasswordAllowed` are set to the realm file's values, and `offline_access`
  is removed from the portal clients' scopes (#795 items 7 and 11), so an existing realm keeps no
  Keycloak default that the file overrides. `--rollback` leaves both as they are.
* The audit event types of the realm file (`enabledEventTypes`) are added to a realm that records
  fewer: only ever added, never removed, and a realm that records every type is left alone.
* `--webauthn-uv` (opt-in, never implied) also requires user verification of WebAuthn keys and
  names the relying party "BuLLM": a key without a PIN or biometric can no longer register or sign
  in, so read docs/runbooks/mfa-and-recovery.md first. Skipped for `--mfa off` and `--rollback`.
* Users who hold `sbam-admin` or `super-admin` enrol TOTP at their next sign-in (see the runbook).
"""

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from importlib import util
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
spec = util.spec_from_file_location("render_realm", HERE / "render_realm.py")
if spec is None or spec.loader is None:  # pragma: no cover
    raise SystemExit("cannot load render_realm.py")
render_realm = util.module_from_spec(spec)
spec.loader.exec_module(render_realm)

STOCK_BROWSER = "browser"


class KeycloakError(Exception):
    pass


class Admin:
    """The few admin REST calls this needs, on urllib (no dependency on the operator's host)."""

    def __init__(self, url: str, realm: str, user: str, password: str) -> None:
        self.base = url.rstrip("/")
        self.realm = realm
        self.token = self._login(user, password)

    def _call(self, method: str, url: str, body: Any = None, form: bool = False) -> Any:
        data = None
        headers = {"Accept": "application/json"}
        if body is not None:
            data = urllib.parse.urlencode(body).encode() if form else json.dumps(body).encode()
            headers["Content-Type"] = (
                "application/x-www-form-urlencoded" if form else "application/json"
            )
        if getattr(self, "token", None):
            headers["Authorization"] = f"Bearer {self.token}"
        if not url.startswith(("http://", "https://")):
            raise KeycloakError(f"not an http(s) URL: {url}")
        req = urllib.request.Request(url, data=data, method=method, headers=headers)  # noqa: S310
        try:
            with urllib.request.urlopen(req, timeout=30) as response:  # noqa: S310
                raw = response.read()
                return (json.loads(raw) if raw else None), dict(response.headers)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode(errors="replace")[:300]
            raise KeycloakError(f"{method} {url}: {exc.code} {detail}") from None
        except urllib.error.URLError as exc:
            raise KeycloakError(f"{method} {url}: {exc.reason}") from None

    def _login(self, user: str, password: str) -> str:
        url = f"{self.base}/realms/master/protocol/openid-connect/token"
        form = {
            "client_id": "admin-cli",
            "grant_type": "password",
            "username": user,
            "password": password,
        }
        body, _ = self._call("POST", url, form, form=True)
        return str(body["access_token"])

    def api(self, method: str, path: str, body: Any = None) -> Any:
        result, _ = self._call(method, f"{self.base}/admin/realms/{self.realm}{path}", body)
        return result

    def login_themes(self) -> set[str]:
        """The login themes this Keycloak has installed (built in and mounted)."""
        info, _ = self._call("GET", f"{self.base}/admin/serverinfo")
        return {t["name"] for t in (info or {}).get("themes", {}).get("login", [])}

    def account_themes(self) -> set[str]:
        """The account-console themes this Keycloak has installed (built in and mounted)."""
        info, _ = self._call("GET", f"{self.base}/admin/serverinfo")
        return {t["name"] for t in (info or {}).get("themes", {}).get("account", [])}

    def post_location(self, path: str, body: Any) -> str:
        _, headers = self._call("POST", f"{self.base}/admin/realms/{self.realm}{path}", body)
        return headers.get("Location", "")


class Plan:
    """What was (or, in a dry run, would be) done, in order."""

    def __init__(self, dry_run: bool) -> None:
        self.dry_run = dry_run
        self.steps: list[str] = []

    def do(self, text: str) -> bool:
        """Record a step; True when it should really be performed."""
        self.steps.append(text)
        return not self.dry_run


def quoted(alias: str) -> str:
    return urllib.parse.quote(alias, safe="")


def flows_with_loa(mode: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The second-factor flows AND their Level-of-Authentication subflows (ADR 0055): the same shape
    render_realm.harden builds, so the live realm and the rendered realm cannot differ."""
    flows, configs = render_realm.mfa_flows(mode)
    render_realm.add_loa({}, flows, configs)  # the realm-level parts are enforce_acr's job
    return flows, configs


def aliases_of_ours() -> list[str]:
    """Every flow alias this script may create, whatever the mode (what a rebuild removes)."""
    names: list[str] = []
    for mode in ("admins", "all", "optional", "password"):
        names += [f["alias"] for f in flows_with_loa(mode)[0]]
    return [*dict.fromkeys(names)]


def fill(
    kc: Admin,
    definitions: dict[str, dict[str, Any]],
    configs: dict[str, dict[str, Any]],
    alias: str,
) -> None:
    """The steps of the existing flow `alias`: create each, set its requirement and config (the
    order of creation is the order of the flow), then fill the sub-flows."""
    steps = definitions[alias]["authenticationExecutions"]
    for step in steps:
        if step["authenticatorFlow"]:
            sub = step["flowAlias"]
            body = {
                "alias": sub,
                "type": "basic-flow",
                "provider": "registration-page-form",
                "description": sub,
            }
            kc.api("POST", f"/authentication/flows/{quoted(alias)}/executions/flow", body)
        else:
            body = {"provider": step["authenticator"]}
            kc.api(
                "POST",
                f"/authentication/flows/{quoted(alias)}/executions/execution",
                body,
            )
    listed = kc.api("GET", f"/authentication/flows/{quoted(alias)}/executions")
    direct = [e for e in listed if e["level"] == 0]
    if len(direct) != len(steps):
        raise KeycloakError(f"{alias}: Keycloak lists {len(direct)} steps, expected {len(steps)}")
    for info, step in zip(direct, steps, strict=True):
        info["requirement"] = step["requirement"]
        kc.api("PUT", f"/authentication/flows/{quoted(alias)}/executions", info)
        if step.get("authenticatorConfig"):
            kc.api(
                "POST",
                f"/authentication/executions/{info['id']}/config",
                configs[step["authenticatorConfig"]],
            )
    for step in steps:
        if step["authenticatorFlow"]:
            fill(kc, definitions, configs, step["flowAlias"])


def flow_matches(kc: Admin, definitions: dict[str, dict[str, Any]], alias: str) -> bool:
    """Does the live flow have exactly these steps and requirements (recursively)?"""
    steps = definitions[alias]["authenticationExecutions"]
    try:
        listed = kc.api("GET", f"/authentication/flows/{quoted(alias)}/executions")
    except KeycloakError:
        return False
    direct = [e for e in listed if e["level"] == 0]
    if len(direct) != len(steps):
        return False
    for info, step in zip(direct, steps, strict=True):
        name = step["flowAlias"] if step["authenticatorFlow"] else step["authenticator"]
        live = info.get("displayName") if step["authenticatorFlow"] else info.get("providerId")
        if live != name or info["requirement"] != step["requirement"]:
            return False
        if step["authenticatorFlow"] and not flow_matches(kc, definitions, step["flowAlias"]):
            return False
    return True


def role_state(kc: Admin) -> tuple[bool, list[str]]:
    """(does the marker role exist, which of the two admin roles include it)."""
    marker = render_realm.MFA_ROLE
    try:
        kc.api("GET", f"/roles/{quoted(marker)}")
    except KeycloakError:
        return False, []
    carriers = []
    for name in render_realm.MFA_ROLES:
        composites = kc.api("GET", f"/roles/{quoted(name)}/composites") or []
        if any(c["name"] == marker for c in composites):
            carriers.append(name)
    return True, carriers


def apply(kc: Admin, mode: str, plan: Plan) -> None:
    realm = kc.api("GET", "")
    marker = render_realm.MFA_ROLE
    # 1. password policy
    wanted_policy = render_realm.PASSWORD_POLICY if mode != "rollback" else ""
    if (realm.get("passwordPolicy") or "") != wanted_policy and plan.do(
        f"set passwordPolicy to {wanted_policy!r}"
    ):
        kc.api("PUT", "", {**realm, "passwordPolicy": wanted_policy})
    if mode == "off":
        return
    # 2. the marker role and the roles that include it
    exists, carriers = role_state(kc)
    want_marker = mode == "admins"
    if want_marker and not exists and plan.do(f"create role {marker!r}"):
        kc.api(
            "POST",
            "/roles",
            {"name": marker, "description": "Marker: sign in with a second factor"},
        )
    for name in render_realm.MFA_ROLES:
        has = name in carriers
        if want_marker and not has and plan.do(f"add {marker!r} to role {name!r}"):
            role = kc.api("GET", f"/roles/{quoted(marker)}")
            kc.api("POST", f"/roles/{quoted(name)}/composites", [role])
        if not want_marker and has and plan.do(f"remove {marker!r} from role {name!r}"):
            role = kc.api("GET", f"/roles/{quoted(marker)}")
            kc.api("DELETE", f"/roles/{quoted(name)}/composites", [role])
    # 3. the flows, then (only then) the binding
    bound = realm.get("browserFlow")
    if mode == "rollback":
        if bound != STOCK_BROWSER and plan.do(f"bind browser flow {STOCK_BROWSER!r}"):
            kc.api("PUT", "", {**kc.api("GET", ""), "browserFlow": STOCK_BROWSER})
        existing = {f["alias"]: f["id"] for f in kc.api("GET", "/authentication/flows")}
        for alias in reversed(aliases_of_ours()):
            if alias in existing and plan.do(f"delete flow {alias!r}"):
                kc.api("DELETE", f"/authentication/flows/{existing[alias]}")
        if exists and plan.do(f"delete role {marker!r}"):
            kc.api("DELETE", f"/roles/{quoted(marker)}")
        return
    flows, config_list = flows_with_loa(mode)
    definitions = {f["alias"]: f for f in flows}
    configs = {c["alias"]: c for c in config_list}
    top = render_realm.FLOW
    rebuilt = False
    if not (bound == top and flow_matches(kc, definitions, top)):
        rebuilt = True
        if bound == top and plan.do(f"unbind {top!r} (rebuilding it)"):
            kc.api("PUT", "", {**kc.api("GET", ""), "browserFlow": STOCK_BROWSER})
        existing = {f["alias"]: f["id"] for f in kc.api("GET", "/authentication/flows")}
        for alias in reversed(aliases_of_ours()):
            if alias in existing and plan.do(f"delete flow {alias!r}"):
                kc.api("DELETE", f"/authentication/flows/{existing[alias]}")
        if plan.do(f"build flow {top!r} ({mode})"):
            kc.api(
                "POST",
                "/authentication/flows",
                {
                    "alias": top,
                    "description": definitions[top]["description"],
                    "providerId": "basic-flow",
                    "topLevel": True,
                    "builtIn": False,
                },
            )
            fill(kc, definitions, configs, top)
            if not flow_matches(kc, definitions, top):  # never bind what is not what was asked
                raise KeycloakError(f"flow {top!r} was built but does not match: not bound")
    if (rebuilt or bound != top) and plan.do(f"bind browser flow {top!r}"):
        kc.api("PUT", "", {**kc.api("GET", ""), "browserFlow": top})


def enforce_realm_flags(kc: Admin, plan: Plan, smtp_configured: bool = False) -> None:
    """The realm's verifyEmail and resetPasswordAllowed as the realm file sets them (#795 item 7):
    a realm imported before the file set them still has Keycloak's defaults. Reset needs a mail
    server (#795 item 8): without one it is off whatever the file says."""
    realm = kc.api("GET", "")
    wanted = render_realm.realm_flags()
    wanted["resetPasswordAllowed"] = wanted["resetPasswordAllowed"] and smtp_configured
    diff = {k: v for k, v in wanted.items() if realm.get(k) is not v}
    if diff and plan.do("set " + ", ".join(f"{k}={str(v).lower()}" for k, v in diff.items())):
        kc.api("PUT", "", {**realm, **diff})


def enforce_audit_events(kc: Admin, plan: Plan) -> None:
    """Every event type the realm file audits is recorded by the live realm (a realm imported
    before the file listed it does not). Types are only added: whatever else the realm records
    stays, and an empty list (Keycloak then records every type) is not narrowed to the file's."""
    config = kc.api("GET", "/events/config") or {}
    live = list(config.get("enabledEventTypes") or [])
    if not live:
        return
    missing = [t for t in render_realm.audit_event_types() if t not in live]
    if missing and plan.do("record audit events " + ", ".join(missing)):
        kc.api("PUT", "/events/config", {**config, "enabledEventTypes": [*live, *missing]})


def enforce_webauthn_policy(kc: Admin, plan: Plan) -> None:
    """The WebAuthn policy of `render_realm.WEBAUTHN_POLICY`: user verification required and the
    relying party named for BuLLM. Only run when the operator asks for it (`--webauthn-uv`)."""
    realm = kc.api("GET", "")
    diff = {k: v for k, v in render_realm.WEBAUTHN_POLICY.items() if realm.get(k) != v}
    if diff and plan.do("set " + ", ".join(f"{k}={v}" for k, v in diff.items())):
        kc.api("PUT", "", {**realm, **diff})


# The BuLLM login theme (#719), mounted by compose.yaml at /opt/keycloak/themes/bullm. The realm
# file has no loginTheme (imported once, pinned by tests): a deployed realm gets it here (#1477).
LOGIN_THEME = "bullm"


def enforce_login_theme(kc: Admin, plan: Plan) -> None:
    """The realm's login theme is the BuLLM one, as the local seed sets it (DIG-14). Only when this
    Keycloak has it installed: a realm pointed at a missing theme would break its sign-in page."""
    realm = kc.api("GET", "")
    if realm.get("loginTheme") == LOGIN_THEME:
        return
    if LOGIN_THEME not in kc.login_themes():
        print(
            f"harden_realm: login theme '{LOGIN_THEME}' is not installed; mount "
            f"compose/keycloak/themes/{LOGIN_THEME} at /opt/keycloak/themes/{LOGIN_THEME} "
            "(compose.yaml does) and run again",
            file=sys.stderr,
        )
        return
    if plan.do(f"set loginTheme={LOGIN_THEME}"):
        kc.api("PUT", "", {**realm, "loginTheme": LOGIN_THEME})


# The BuLLM account-console theme (accountTheme), mounted the same way as LOGIN_THEME. The account
# console is publicly reachable (/realms/bullm/account/*): a deployed realm gets it here (accountTheme).
ACCOUNT_THEME = render_realm.ACCOUNT_THEME


def enforce_account_theme(kc: Admin, plan: Plan) -> None:
    """The realm's account theme is the BuLLM one, same reason and shape as `enforce_login_theme`.
    Only when this Keycloak has it installed: a realm pointed at a missing theme would break the
    account console."""
    realm = kc.api("GET", "")
    if realm.get("accountTheme") == ACCOUNT_THEME:
        return
    if ACCOUNT_THEME not in kc.account_themes():
        print(
            f"harden_realm: account theme '{ACCOUNT_THEME}' is not installed; mount "
            f"compose/keycloak/themes/{ACCOUNT_THEME} at /opt/keycloak/themes/{ACCOUNT_THEME} "
            "(compose.yaml does) and run again",
            file=sys.stderr,
        )
        return
    if plan.do(f"set accountTheme={ACCOUNT_THEME}"):
        kc.api("PUT", "", {**realm, "accountTheme": ACCOUNT_THEME})


def enforce_smtp(
    kc: Admin,
    plan: Plan,
    smtp: dict[str, str] | None,
    password: str | None,
    password_changed: bool = False,
) -> None:
    """The realm's mail server as SBAM_SMTP_* describe it (#795 item 8). Keycloak masks the stored
    password, so the password is sent when the realm has none, when `password_changed`, or with any
    other change (the PUT replaces the whole block). None leaves the realm's mail server alone."""
    if smtp is None:
        return
    realm = kc.api("GET", "")
    live = dict(realm.get("smtpServer") or {})
    stored_password = bool(live.pop("password", None))
    wanted = dict(smtp)
    if smtp.get("auth") == "true":
        if not password:
            missing = render_realm.SMTP_PASSWORD_ENV
            raise KeycloakError(f"SBAM_SMTP_USER is set but {missing} is not")
        if live == wanted and stored_password and not password_changed:
            return
        wanted["password"] = password
    elif live == wanted:
        return
    if plan.do(f"set the mail server {smtp['host']}:{smtp['port']} (from {smtp['from']})"):
        kc.api("PUT", "", {**realm, "smtpServer": wanted})


def strip_offline_access(kc: Admin, plan: Plan) -> None:
    """No offline tokens for the portal clients (#795 item 11): remove `offline_access` from their
    default and optional client scopes, where Keycloak's client defaults may have put it."""
    scope = render_realm.OFFLINE_SCOPE
    for client_id in render_realm.portal_client_ids():
        found = kc.api("GET", f"/clients?clientId={quoted(client_id)}") or []
        if not found:
            raise KeycloakError(f"client {client_id!r} is missing from the realm")
        cid = found[0]["id"]
        for kind in ("default", "optional"):
            for linked in kc.api("GET", f"/clients/{cid}/{kind}-client-scopes") or []:
                if linked["name"] == scope and plan.do(
                    f"remove {scope!r} from {client_id!r} {kind} client scopes"
                ):
                    kc.api("DELETE", f"/clients/{cid}/{kind}-client-scopes/{linked['id']}")


def sync_web_clients(kc: Admin, origin: str, plan: Plan) -> None:
    """Set each portal client's redirect URIs, web origins and post-logout URI to exactly the ones
    for `origin` (#795): the realm is imported once, so a changed SBAM_PORTAL_HOST reaches the
    clients only here, else sign-in fails with `Invalid parameter: redirect_uri`."""
    for client_id, want in render_realm.web_client_uris(origin).items():
        found = kc.api("GET", f"/clients?clientId={quoted(client_id)}") or []
        if not found:
            raise KeycloakError(f"client {client_id!r} is missing from the realm")
        client = found[0]
        attributes = client.get("attributes") or {}
        if (
            client.get("redirectUris") == want["redirectUris"]
            and client.get("webOrigins") == want["webOrigins"]
            and attributes.get("post.logout.redirect.uris") == want["postLogout"]
        ):
            continue
        if plan.do(f"set {client_id!r} sign-in URIs for {origin}"):
            attributes["post.logout.redirect.uris"] = want["postLogout"]
            body = {
                **client,
                "redirectUris": want["redirectUris"],
                "webOrigins": want["webOrigins"],
                "attributes": attributes,
            }
            kc.api("PUT", f"/clients/{client['id']}", body)


def enforce_acr(kc: Admin, mode: str, plan: Plan) -> None:
    """ADR 0055: the realm emits `acr` from the level actually completed. The LoA flows alone are not
    enough: the realm needs the `acr.loa.map`, the `acr` client scope with its mapper, and each portal
    client must use that scope with the map. Only in a mode with a second factor."""
    scratch: dict[str, Any] = {"attributes": {}, "clientScopes": [], "clients": []}
    flows, configs = render_realm.mfa_flows(mode)
    render_realm.add_loa(scratch, flows, configs)
    realm = kc.api("GET", "")
    attributes = dict(realm.get("attributes") or {})
    if attributes.get("acr.loa.map") != render_realm.LOA_MAP and plan.do("set realm acr.loa.map"):
        kc.api("PUT", "", {**realm, "attributes": {**attributes, "acr.loa.map": render_realm.LOA_MAP}})
    wanted_scope = scratch["clientScopes"][0]
    scopes = kc.api("GET", "/client-scopes") or []
    scope = next((s for s in scopes if s.get("name") == wanted_scope["name"]), None)
    if scope is None and plan.do("create client scope 'acr'"):
        kc.api("POST", "/client-scopes", wanted_scope)
        scopes = kc.api("GET", "/client-scopes") or []
        scope = next((s for s in scopes if s.get("name") == wanted_scope["name"]), None)
    if scope is None:  # dry run: the scope would be created above
        return
    for client_id in render_realm.portal_client_ids():
        found = kc.api("GET", f"/clients?clientId={quoted(client_id)}") or []
        if not found:
            raise KeycloakError(f"client {client_id!r} is missing from the realm")
        client = found[0]
        attrs = dict(client.get("attributes") or {})
        want = {
            "acr.loa.map": render_realm.LOA_MAP,
            "default.acr.values": "2",
            "minimum.acr.value": "2",  # an explicit acr_values=1 is raised to 2: MFA cannot be skipped by asking
        }
        if any(attrs.get(k) != v for k, v in want.items()) and plan.do(f"set {client_id!r} acr map"):
            kc.api("PUT", f"/clients/{client['id']}", {**client, "attributes": {**attrs, **want}})
        defaults = client.get("defaultClientScopes") or []
        if "acr" not in defaults and plan.do(f"add acr scope to {client_id!r}"):
            kc.api("PUT", f"/clients/{client['id']}/default-client-scopes/{scope['id']}")


# Keycloak's own clients. Any OTHER client that can sign a user in with a password (browser or direct grant) and is
# not a portal client reaches a token WITHOUT the second factor (it has no `acr` wiring), so the activation gate
# names it. `sbam-swagger` is created by seed.sh for local development only and never exists in a deployed realm.
BUILTIN_CLIENTS = frozenset(
    {"account", "account-console", "admin-cli", "broker", "realm-management", "security-admin-console"}
)


def unexpected_login_clients(kc: Admin, allowed: frozenset[str]) -> list[str]:
    """Clients that can sign a user in WITHOUT the browser flow's second factor: any non-portal login client
    (standard, implicit or direct grant; not Keycloak's own, not explicitly allowed) and any portal client that
    enables a direct (ROPC) or implicit grant."""
    portals = frozenset(render_realm.portal_client_ids())
    known = BUILTIN_CLIENTS | portals | allowed
    found = kc.api("GET", "/clients?max=1000") or []
    out = []
    for c in found:
        name = c["clientId"]
        direct = c.get("directAccessGrantsEnabled") or c.get("implicitFlowEnabled")
        if name in portals:  # a portal signs in through the browser flow ONLY: a direct (password) grant or an
            if direct:  # implicit flow skips it, and so the second factor
                out.append(name)
        elif name not in known and (c.get("standardFlowEnabled") or direct):
            out.append(name)
    return sorted(out)


AUTH_TIME_MAPPER = {
    "name": "auth_time",
    "protocol": "openid-connect",
    "protocolMapper": "oidc-usersessionmodel-note-mapper",
    "config": {
        "user.session.note": "AUTH_TIME",
        "claim.name": "auth_time",
        "jsonType.label": "long",
        "access.token.claim": "true",
        "id.token.claim": "true",
        "introspection.token.claim": "true",
    },
}


def enforce_auth_time_mapper(kc: Admin, plan: Plan) -> None:
    """Plan/repair ONLY the basic scope's standard signed authentication timestamp.

    Missing/ambiguous scopes or conflicting claim producers require operator review.
    Never creates a scope, changes its client links, deletes other mappers or infers MFA.
    """
    scopes = kc.api("GET", "/client-scopes")
    if not isinstance(scopes, list):
        raise KeycloakError("auth_time mapper: invalid client-scope inventory")
    matches = [s for s in scopes if isinstance(s, dict) and s.get("name") == "basic"]
    if len(matches) != 1 or not isinstance(matches[0].get("id"), str) or not matches[0]["id"]:
        raise KeycloakError("auth_time mapper: exactly one existing basic scope required")
    scope = matches[0]
    if scope.get("protocol") != "openid-connect":
        raise KeycloakError("auth_time mapper: basic scope protocol refused")
    path = f"/client-scopes/{quoted(scope['id'])}/protocol-mappers/models"
    mappers = kc.api("GET", path)
    if not isinstance(mappers, list) or any(not isinstance(m, dict) for m in mappers):
        raise KeycloakError("auth_time mapper: invalid mapper inventory")
    candidates = []
    for mapper in mappers:
        config = mapper.get("config", {})
        if not isinstance(config, dict):
            raise KeycloakError("auth_time mapper: invalid mapper configuration")
        if mapper.get("name") == "auth_time" or config.get("claim.name") == "auth_time":
            candidates.append(mapper)
    if len(candidates) > 1:
        raise KeycloakError("auth_time mapper: ambiguous claim producers refused")
    if not candidates:
        if plan.do("add signed auth_time mapper to basic client scope"):
            kc.api("POST", path, AUTH_TIME_MAPPER)
        return
    current = candidates[0]
    if (
        current.get("name") != "auth_time"
        or current.get("protocol") != "openid-connect"
        or current.get("protocolMapper") != AUTH_TIME_MAPPER["protocolMapper"]
    ):
        raise KeycloakError("auth_time mapper: conflicting claim producer refused")
    desired_config = AUTH_TIME_MAPPER["config"]
    if all(current["config"].get(k) == v for k, v in desired_config.items()):
        return
    mapper_id = current.get("id")
    if not isinstance(mapper_id, str) or not mapper_id:
        raise KeycloakError("auth_time mapper: existing mapper identity required")
    # Preserve provider metadata and unrelated configuration keys on an exact owned mapper.
    replacement = {**current, "config": {**current["config"], **desired_config}}
    if plan.do("repair signed auth_time mapper in basic client scope"):
        kc.api("PUT", f"{path}/{quoted(mapper_id)}", replacement)


EMAIL_VERIFIED_MAPPER = {
    "name": "email verified",
    "protocol": "openid-connect",
    "protocolMapper": "oidc-usermodel-property-mapper",
    "config": {
        "user.attribute": "emailVerified",
        "claim.name": "email_verified",
        "jsonType.label": "boolean",
        "access.token.claim": "true",
        "id.token.claim": "true",
        "introspection.token.claim": "true",
    },
}


def enforce_email_verified_mapper(kc: Admin, plan: Plan) -> None:
    """Plan/repair ONLY the email scope's standard email_verified claim mapper.

    `--import-realm` skips a realm that already exists, so a realm provisioned before this mapper
    was added to the realm file never receives it on a plain restart (same drift class as
    `enforce_auth_time_mapper`/AUTH-01): every access token for that realm keeps missing
    `email_verified`, and invitations/service.py's accept_membership (`ok = bool(email) and
    account.email_verified`) then always takes the ok=False branch and 404s (#1564).

    Missing/ambiguous scopes or conflicting claim producers require operator review.
    Never creates a scope, changes its client links, deletes other mappers or infers verification.
    """
    scopes = kc.api("GET", "/client-scopes")
    if not isinstance(scopes, list):
        raise KeycloakError("email_verified mapper: invalid client-scope inventory")
    matches = [s for s in scopes if isinstance(s, dict) and s.get("name") == "email"]
    if len(matches) != 1 or not isinstance(matches[0].get("id"), str) or not matches[0]["id"]:
        raise KeycloakError("email_verified mapper: exactly one existing email scope required")
    scope = matches[0]
    if scope.get("protocol") != "openid-connect":
        raise KeycloakError("email_verified mapper: email scope protocol refused")
    path = f"/client-scopes/{quoted(scope['id'])}/protocol-mappers/models"
    mappers = kc.api("GET", path)
    if not isinstance(mappers, list) or any(not isinstance(m, dict) for m in mappers):
        raise KeycloakError("email_verified mapper: invalid mapper inventory")
    candidates = []
    for mapper in mappers:
        config = mapper.get("config", {})
        if not isinstance(config, dict):
            raise KeycloakError("email_verified mapper: invalid mapper configuration")
        if mapper.get("name") == "email verified" or config.get("claim.name") == "email_verified":
            candidates.append(mapper)
    if len(candidates) > 1:
        raise KeycloakError("email_verified mapper: ambiguous claim producers refused")
    if not candidates:
        if plan.do("add email_verified mapper to email client scope"):
            kc.api("POST", path, EMAIL_VERIFIED_MAPPER)
        return
    current = candidates[0]
    if (
        current.get("name") != "email verified"
        or current.get("protocol") != "openid-connect"
        or current.get("protocolMapper") != EMAIL_VERIFIED_MAPPER["protocolMapper"]
    ):
        raise KeycloakError("email_verified mapper: conflicting claim producer refused")
    desired_config = EMAIL_VERIFIED_MAPPER["config"]
    if all(current["config"].get(k) == v for k, v in desired_config.items()):
        return
    mapper_id = current.get("id")
    if not isinstance(mapper_id, str) or not mapper_id:
        raise KeycloakError("email_verified mapper: existing mapper identity required")
    # Preserve provider metadata and unrelated configuration keys on an exact owned mapper.
    replacement = {**current, "config": {**current["config"], **desired_config}}
    if plan.do("repair email_verified mapper in email client scope"):
        kc.api("PUT", f"{path}/{quoted(mapper_id)}", replacement)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--url", required=True, help="Keycloak base URL, e.g. http://localhost:8080"
    )
    parser.add_argument("--realm", default="bullm")
    parser.add_argument(
        "--auth-time-only",
        action="store_true",
        help="plan only the existing basic-scope auth_time repair; no other hardening",
    )
    parser.add_argument(
        "--apply-auth-time",
        action="store_true",
        help="apply the reviewed auth_time-only plan (requires --auth-time-only)",
    )
    parser.add_argument(
        "--email-verified-only",
        action="store_true",
        help="plan only the existing email-scope email_verified repair; no other hardening",
    )
    parser.add_argument(
        "--apply-email-verified",
        action="store_true",
        help="apply the reviewed email-verified-only plan (requires --email-verified-only)",
    )
    parser.add_argument("--admin-user", default="admin")
    parser.add_argument("--mfa", choices=render_realm.MFA_MODES, default=render_realm.DEFAULT_MFA)
    parser.add_argument("--rollback", action="store_true", help="undo this script's changes")
    parser.add_argument("--dry-run", action="store_true", help="print the changes, make none")
    parser.add_argument(
        "--verify",
        action="store_true",
        help="ACTIVATION GATE: change nothing; exit 1 and list every difference unless the realm is "
        "already hardened (MFA-all required-OTP flow, acr.loa.map and the acr scope on the portal clients)",
    )
    parser.add_argument(
        "--allow-login-client",
        action="append",
        default=[],
        metavar="CLIENT_ID",
        help="--verify: a non-portal client that may sign users in (a LOCAL rehearsal's sbam-swagger); never in a "
        "deployed realm, where any other login client is a way around the second factor",
    )
    parser.add_argument(
        "--smtp-password-changed",
        action="store_true",
        help=f"send {render_realm.SMTP_PASSWORD_ENV} again (Keycloak never shows the stored one)",
    )
    parser.add_argument(
        "--webauthn-uv",
        action="store_true",
        help="opt in: require user verification for WebAuthn keys and name the RP 'BuLLM' "
        "(keys without a PIN or biometric stop working; see the MFA runbook)",
    )
    parser.add_argument(
        "--blacklist-mounted",
        action="store_true",
        help=f"confirm {render_realm.BLACKLIST} is in Keycloak's data/password-blacklists/",
    )
    host = os.environ.get("SBAM_PORTAL_HOST")
    parser.add_argument(
        "--origin",
        default=f"https://{host}" if host else None,
        help="public portal origin whose sign-in URIs the portal clients get "
        "(default: https://$SBAM_PORTAL_HOST)",
    )
    args = parser.parse_args(argv)
    if args.verify:
        if args.rollback or args.mfa == "off" or args.auth_time_only or args.email_verified_only:
            parser.error("--verify checks the hardened state: use it with --mfa admins|all|optional|password only")
        args.dry_run = True  # read-only by construction: every step below is planned, never done
    if args.apply_auth_time and not args.auth_time_only:
        parser.error("--apply-auth-time requires --auth-time-only")
    if args.apply_email_verified and not args.email_verified_only:
        parser.error("--apply-email-verified requires --email-verified-only")
    if args.auth_time_only and args.email_verified_only:
        parser.error(
            "--auth-time-only and --email-verified-only are mutually exclusive: run them separately"
        )
    if args.auth_time_only:
        if args.rollback:
            parser.error("auth_time is required for session enforcement; no automatic rollback")
        password = os.environ.get("KEYCLOAK_ADMIN_PASSWORD")
        if not password:
            print("KEYCLOAK_ADMIN_PASSWORD is not set", file=sys.stderr)
            return 2
        # Plan-first default for this newly added operation. The explicit apply switch is
        # for the realm owner after reviewing the offline-tested plan, never auto-run.
        plan = Plan(dry_run=args.dry_run or not args.apply_auth_time)
        try:
            kc = Admin(args.url, args.realm, args.admin_user, password)
            enforce_auth_time_mapper(kc, plan)
        except KeycloakError as exc:
            print(f"harden_realm: {exc}", file=sys.stderr)
            return 1
        for step in plan.steps:
            print(("would " if plan.dry_run else "") + step)
        if not plan.steps:
            print("nothing to change: basic auth_time mapper is already as wanted")
        return 0
    if args.email_verified_only:
        if args.rollback:
            parser.error("email_verified has no automatic rollback")
        password = os.environ.get("KEYCLOAK_ADMIN_PASSWORD")
        if not password:
            print("KEYCLOAK_ADMIN_PASSWORD is not set", file=sys.stderr)
            return 2
        # Plan-first default for this newly added operation. The explicit apply switch is
        # for the realm owner after reviewing the offline-tested plan, never auto-run.
        plan = Plan(dry_run=args.dry_run or not args.apply_email_verified)
        try:
            kc = Admin(args.url, args.realm, args.admin_user, password)
            enforce_email_verified_mapper(kc, plan)
        except KeycloakError as exc:
            print(f"harden_realm: {exc}", file=sys.stderr)
            return 1
        for step in plan.steps:
            print(("would " if plan.dry_run else "") + step)
        if not plan.steps:
            print("nothing to change: email scope email_verified mapper is already as wanted")
        return 0
    if args.origin:
        try:
            args.origin = render_realm.public_origin(args.origin)
        except ValueError as exc:
            print(f"harden_realm: {exc}", file=sys.stderr)
            return 2
    try:
        smtp = render_realm.smtp_server()
    except ValueError as exc:
        print(f"harden_realm: {exc}", file=sys.stderr)
        return 2
    mode = "rollback" if args.rollback else args.mfa
    if mode != "rollback" and not args.blacklist_mounted:
        print(
            f"refusing: the policy names {render_realm.BLACKLIST}; mount it (compose.deploy.yaml) "
            "and pass --blacklist-mounted, or every password change is rejected",
            file=sys.stderr,
        )
        return 2
    password = os.environ.get("KEYCLOAK_ADMIN_PASSWORD")
    if not password:
        print("KEYCLOAK_ADMIN_PASSWORD is not set", file=sys.stderr)
        return 2
    plan = Plan(args.dry_run)
    try:
        kc = Admin(args.url, args.realm, args.admin_user, password)
        apply(kc, mode, plan)
        if mode != "rollback":
            enforce_smtp(
                kc,
                plan,
                smtp,
                os.environ.get(render_realm.SMTP_PASSWORD_ENV),
                args.smtp_password_changed,
            )
            enforce_realm_flags(kc, plan, smtp_configured=smtp is not None)
            enforce_login_theme(kc, plan)
            enforce_account_theme(kc, plan)
            enforce_audit_events(kc, plan)
            if mode != "off":
                enforce_acr(kc, mode, plan)
            if args.webauthn_uv and mode != "off":
                enforce_webauthn_policy(kc, plan)
            strip_offline_access(kc, plan)
            if args.verify:  # the gate also refuses a login path that skips the second factor
                for client_id in unexpected_login_clients(kc, frozenset(args.allow_login_client)):
                    plan.steps.append(
                        f"login client {client_id!r} can sign users in without the second factor (not a portal client, "
                        "or a portal with a direct/implicit grant): remove it, or --allow-login-client for a local rehearsal"
                    )
            if smtp is None:
                print(f"harden_realm: {render_realm.NO_SMTP}", file=sys.stderr)
        if args.origin:
            sync_web_clients(kc, args.origin, plan)
    except KeycloakError as exc:
        print(f"harden_realm: {exc}", file=sys.stderr)
        return 1
    for step in plan.steps:
        print(("would " if args.dry_run else "") + step)
    if not plan.steps:
        print("nothing to change: the realm is already as wanted")
    if not args.origin:
        print("portal client URIs not checked: pass --origin or set SBAM_PORTAL_HOST")
    if args.verify and plan.steps:
        print(
            f"realm NOT hardened: {len(plan.steps)} difference(s); run harden_realm.py without --verify",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
