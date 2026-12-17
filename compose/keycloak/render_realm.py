#!/usr/bin/env python3
"""Render compose/keycloak/realm-bullm.json for a deployed origin (E16.3, #142).

The committed realm file is the local-dev form: its redirect URIs and web origins are
`http://localhost:${WEB_PORT:3000}` (Keycloak fills the placeholder from the container env). A
deployed environment serves the portals at https://<SBAM_PORTAL_HOST>, so this rewrites every such
URL and writes the file that compose.deploy.yaml mounts through SBAM_REALM_FILE. The committed file
is not changed.

The same step hardens the sign-in for a deployed environment (A-18, #438): a password policy and a
second factor. The committed dev file keeps both off, so the seed users still work.

* Password policy: at least 12 characters, not one of the last 5, not the username or email, and not
  in `password-blacklist.txt`. compose.deploy.yaml mounts that file where Keycloak looks for it: a
  policy that names a missing file rejects every password change, and an unknown policy name stops
  Keycloak from starting, so the policy string is checked against a real Keycloak (see
  tests/integration/test_a18_keycloak_hardening.py).
* Second factor (`--mfa`): `optional` (default) asks for a second factor ONLY of a user who has one
  enrolled (TOTP or a WebAuthn key) and never sends anyone to enrol at a normal sign-in; the
  super-admin keeps the key-only rule. Enrolment is mandatory only where the account is created
  (invitation acceptance), not here. A password-only sign-in stays at `acr` 1, so a sensitive
  operation that needs level 2 still triggers step-up. `admins` (was the default) asks TOTP or a WebAuthn security key of every user
  who holds `sbam-admin` or `super-admin`; `all` asks everyone (the FDE policy flag); `off` leaves
  the browser flow as Keycloak ships it. A user with no second factor yet is sent to set up TOTP at
  that sign-in and can add a key afterwards (see `mfa_flows`).
* The two admin roles include the marker role `mfa-required`, which a single role condition in the
  flow tests (two conditions on a subflow are ANDed, and two subflows would ask a user with both
  roles twice). SBAM keeps only its three portal roles from a token: the marker is invisible to it.

    python compose/keycloak/render_realm.py \\
        --origin https://portal.example.com --out /etc/sbam/realm-bullm.json \\
        [--mfa admins|all|off] [--webauthn-uv]

`--webauthn-uv` (opt-in, off by default) also requires user verification (PIN or biometric) of a
WebAuthn security key and names the relying party "BuLLM" on the registration prompt, in both the
realm this renders and (harden_realm.py `--webauthn-uv`) an existing one. It is off by default
because a key without a PIN or biometric can no longer register or sign in once it is on: see
docs/runbooks/mfa-and-recovery.md before turning it on.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import urlsplit

REALM = Path(__file__).with_name("realm-bullm.json")
LOCAL_ORIGIN = "http://localhost:${WEB_PORT:3000}"

# The file name is relative to Keycloak's data/password-blacklists/ (see compose.deploy.yaml).
BLACKLIST = "common-passwords.txt"
PASSWORD_POLICY = (
    "length(12) and passwordHistory(5) and notUsername and notEmail "
    f"and passwordBlacklist({BLACKLIST})"
)
MFA_ROLE = "mfa-required"
MFA_ROLES = ("sbam-admin", "super-admin")  # the roles that include MFA_ROLE
MFA_MODES = ("admins", "all", "optional", "password", "off")
# Mandatory by default: every user signs in with a second factor (TOTP or a WebAuthn key; the first
# sign-in enrols, so nobody is locked out). `admins` and `off` remain explicit, reviewed choices.
DEFAULT_MFA = "password"  # Blue: password sign-in for everyone; only the super-admin keeps a security key
SUPER_ADMIN_ROLE = "super-admin"  # phishing-resistant: a WebAuthn key only, never TOTP
FLOW = "browser-mfa"
# #795 item 7: set explicitly in the realm file, never left to Keycloak's defaults, and enforced on
# an existing realm by harden_realm.py. The values live in realm-bullm.json (realm_flags).
REALM_FLAGS = ("verifyEmail", "resetPasswordAllowed")
# #795 item 8: a deployed realm's mail server, from the operator's environment (names and defaults
# in compose/.env.example). Without SBAM_SMTP_HOST there is no mail server, and resetPasswordAllowed
# is turned off: a "Forgot password?" link that cannot send its email only strands the user.
# The password's env var name (not a password): harden_realm.py sets it on the live realm only.
SMTP_PASSWORD_ENV = "SBAM_SMTP_PASSWORD"  # noqa: S105
NO_SMTP = "SBAM_SMTP_HOST is not set: no mail server, so self-service password reset stays off"


# Opt-in (`--webauthn-uv`): realm settings for the WebAuthn security key, which Keycloak otherwise
# leaves at "not specified" and the RP name "keycloak". The relying-party id is left empty so it
# follows the deploy hostname. Used by `harden` here and by harden_realm.enforce_webauthn_policy.
WEBAUTHN_POLICY = {
    "webAuthnPolicyUserVerificationRequirement": "required",
    "webAuthnPolicyRpEntityName": "BuLLM",
}


# The BuLLM login theme (compose/keycloak/themes/bullm), selected by every deployed realm (#719).
LOGIN_THEME = "bullm"
# The BuLLM account-console theme (compose/keycloak/themes/bullm/account): the Account Console v3
# (`/realms/bullm/account/*`, publicly reachable through the proxy) gets the same branding as sign-in.
ACCOUNT_THEME = "bullm"


def smtp_server(env: Mapping[str, str] | None = None) -> dict[str, str] | None:
    """Keycloak's `smtpServer` block (string values, as Keycloak stores them) without the password,
    or None when SBAM_SMTP_HOST is unset. ValueError for a bad port or a missing from address."""
    env = os.environ if env is None else env
    host = env.get("SBAM_SMTP_HOST", "").strip()
    if not host:
        return None
    port = env.get("SBAM_SMTP_PORT", "587").strip()
    if not port.isdigit() or not 0 < int(port) < 65536:
        raise ValueError(f"SBAM_SMTP_PORT must be a TCP port, got {port!r}")
    sender = env.get("SBAM_SMTP_FROM", "").strip()
    if "@" not in sender:
        raise ValueError("SBAM_SMTP_FROM must be the sender address when SBAM_SMTP_HOST is set")
    flag = {"true": "true", "false": "false"}
    starttls = flag.get(env.get("SBAM_SMTP_STARTTLS", "true").strip().lower())
    ssl = flag.get(env.get("SBAM_SMTP_SSL", "false").strip().lower())
    if starttls is None or ssl is None:
        raise ValueError("SBAM_SMTP_STARTTLS and SBAM_SMTP_SSL must be true or false")
    user = env.get("SBAM_SMTP_USER", "").strip()
    block = {
        "host": host,
        "port": port,
        "from": sender,
        "fromDisplayName": env.get("SBAM_SMTP_FROM_NAME", "SBAM").strip() or "SBAM",
        "starttls": starttls,
        "ssl": ssl,
        "auth": "true" if user else "false",
    }
    if user:
        block["user"] = user
    return block


# #795 item 11: the portal clients never get offline tokens (refresh tokens that outlive the SSO
# session): the scope is in neither of their scope lists, and harden_realm.py removes it.
OFFLINE_SCOPE = "offline_access"


def _step(
    name: str,
    requirement: str,
    priority: int,
    *,
    flow: bool = False,
    setup: bool = False,
    **extra: object,
) -> dict:
    key = "flowAlias" if flow else "authenticator"
    return {
        key: name,
        "requirement": requirement,
        "priority": priority,
        "authenticatorFlow": flow,
        "userSetupAllowed": setup,
        **extra,
    }


def mfa_flows(mode: str) -> tuple[list[dict], list[dict]]:
    """The browser flow with a second factor, and the authenticator config it needs. Same shape as
    Keycloak's own `browser` flow (organization, cookie, identity provider redirector, forms), with
    a second factor after the password: asked only of users holding MFA_ROLE (`admins`) or of
    everyone (`all`). The second factor is two conditional steps, because no single Keycloak step
    does both halves:

    * `choose`: Keycloak's stock "conditional 2FA". A user with a TOTP or a WebAuthn credential
      is asked for it (for the one they have, or to pick when they have both).
    * `enrol`: only when neither was used in this sign-in (`Condition - credential`, included =
      false: that condition looks at what was *used*, not at what is configured), so the user has
      no second factor yet and is sent to set up TOTP. An OTP step that is REQUIRED with user setup
      allowed is the only shape that enrols; an ALTERNATIVE one has nothing to enrol into and the
      sign-in fails.
    """
    forms = f"{FLOW} forms"
    organization = f"{FLOW} organization"
    org_conditional = f"{FLOW} conditional organization"
    second = f"{FLOW} second factor"
    choose = f"{FLOW} choose factor"
    enrol = f"{FLOW} enrol factor"
    nothing_used = f"{MFA_ROLE}-no-factor-used"

    def basic(alias: str, steps: list[dict], *, top: bool = False) -> dict:
        return {
            "alias": alias,
            "description": "SBAM: password, then TOTP or WebAuthn" if top else alias,
            "providerId": "basic-flow",
            "topLevel": top,
            "builtIn": False,
            "authenticationExecutions": steps,
        }

    # DIG-8: Keycloak's own Organization step, as its stock browser flow has it (identity-first: the
    # username page, then the password page). It is the only step that asks a member of two
    # organisations (tenants) which one to work in when the portal requests the `organization`
    # scope; without it the token carries no tenant and every tenant route answers 404. It cannot
    # follow a username-and-password form (Keycloak refuses the sign-in). Keycloak runs it only when
    # the client asks for `organization` (the FDE portal: username page, then password page); the
    # admin portal does not, so its sign-in stays one form.
    flows = [
        basic(
            FLOW,
            [
                _step(organization, "ALTERNATIVE", 5, flow=True),
                _step("auth-cookie", "ALTERNATIVE", 10),
                _step("identity-provider-redirector", "ALTERNATIVE", 25),
                _step(forms, "ALTERNATIVE", 30, flow=True),
            ],
            top=True,
        ),
        basic(organization, [_step(org_conditional, "CONDITIONAL", 10, flow=True)]),
        basic(
            org_conditional,
            [
                _step("conditional-user-configured", "REQUIRED", 10),
                _step("organization", "ALTERNATIVE", 20),
            ],
        ),
    ]
    if mode in ("optional", "password"):
        # No Keycloak organisation step: once the realm holds an Organization, that step turns EVERY sign-in
        # into username page then password page (identity-first), the unwanted second screen. The workspace
        # picker (ADR 0053) is the only tenant picker, and neither portal asks for the organization scope.
        flows[0]["authenticationExecutions"] = [
            step for step in flows[0]["authenticationExecutions"] if step.get("flowAlias") != organization
        ]
        flows = [f for f in flows if f["alias"] not in (organization, org_conditional)]
    password = _step("auth-username-password-form", "REQUIRED", 10)
    configs: list[dict] = [
        {
            "alias": nothing_used,
            "config": {"credentials": "otp##webauthn##webauthn-passwordless", "included": "false"},
        }
    ]
    factor = [
        basic(
            second,
            [
                _step(choose, "CONDITIONAL", 10, flow=True),
                _step(enrol, "CONDITIONAL", 20, flow=True),
            ],
        ),
        basic(
            choose,
            [
                _step("conditional-user-configured", "REQUIRED", 10),
                _step(
                    "webauthn-authenticator", "ALTERNATIVE", 20
                ),  # a key first, when they have one
                _step("auth-otp-form", "ALTERNATIVE", 30),
            ],
        ),
        basic(
            enrol,
            [
                _step("conditional-credential", "REQUIRED", 10, authenticatorConfig=nothing_used),
                _step("auth-otp-form", "REQUIRED", 20, setup=True),
            ],
        ),
    ]
    # The super-admin signs in with a WebAuthn security key ONLY (phishing-resistant: no code to
    # relay, no TOTP fallback). A super-admin with no key yet registers one at the next sign-in,
    # straight after the password, so nobody is locked out; losing the key is recovered through a
    # second super-admin or the break-glass procedure (docs/runbooks/mfa-and-recovery.md).
    super_flow = f"{FLOW} super-admin key"
    standard = f"{FLOW} standard factor"
    is_super = _step(
        "conditional-user-role", "REQUIRED", 10, authenticatorConfig="super-admin-role"
    )
    not_super = _step(
        "conditional-user-role", "REQUIRED", 10, authenticatorConfig="not-super-admin"
    )
    configs.append(
        {
            "alias": "super-admin-role",
            "config": {"condUserRole": SUPER_ADMIN_ROLE, "negate": "false"},
        }
    )
    configs.append(
        {"alias": "not-super-admin", "config": {"condUserRole": SUPER_ADMIN_ROLE, "negate": "true"}}
    )
    factor.append(
        basic(super_flow, [is_super, _step("webauthn-authenticator", "REQUIRED", 20, setup=True)])
    )
    if mode in ("optional", "password"):
        # `password`: only the super-admin flow below (no optional factor, ONE level-2 condition).
        # Level 2 only when a factor is actually used: the LoA condition sits in the SAME flow as the
        # "user has a factor" condition (conditions in one flow are ANDed), so a password-only user
        # skips the flow, is never sent to enrol, and keeps acr 1.
        level2_super = f"{FLOW} level 2 super-admin key"
        level2_user = f"{FLOW} level 2 optional factor"
        factor += [
            basic(
                level2_super,
                [
                    _step("conditional-level-of-authentication", "REQUIRED", 5, authenticatorConfig=f"{FLOW}-loa-2-super"),
                    is_super,
                    _step("webauthn-authenticator", "REQUIRED", 20, setup=True),
                ],
            ),
        ]
        if mode == "optional":
            factor.append(
                basic(
                    level2_user,
                    [
                        _step("conditional-level-of-authentication", "REQUIRED", 5, authenticatorConfig=f"{FLOW}-loa-2-user"),
                        not_super,
                        _step("conditional-user-configured", "REQUIRED", 15),
                        _step("webauthn-authenticator", "ALTERNATIVE", 20),
                        _step("auth-otp-form", "ALTERNATIVE", 30),
                    ],
                ),
            )
        for suffix in ("super", "user") if mode == "optional" else ("super",):
            configs.append(
                {
                    "alias": f"{FLOW}-loa-2-{suffix}",
                    "config": {"loa-condition-level": "2", "loa-max-age": "36000"},
                }
            )
        flows.append(
            basic(
                forms,
                [
                    password,
                    _step(level2_super, "CONDITIONAL", 20, flow=True),
                    *([_step(level2_user, "CONDITIONAL", 30, flow=True)] if mode == "optional" else []),
                ],
            )
        )
    elif mode == "all":
        factor.append(basic(standard, [not_super, _step(second, "REQUIRED", 20, flow=True)]))
        flows.append(
            basic(
                forms,
                [
                    password,
                    _step(super_flow, "CONDITIONAL", 20, flow=True),
                    _step(standard, "CONDITIONAL", 30, flow=True),
                ],
            )
        )
    else:
        gate = f"{FLOW} admins"
        role = _step("conditional-user-role", "REQUIRED", 10, authenticatorConfig=MFA_ROLE)
        flows.append(
            basic(
                forms,
                [
                    password,
                    _step(super_flow, "CONDITIONAL", 20, flow=True),
                    _step(gate, "CONDITIONAL", 30, flow=True),
                ],
            )
        )
        factor.append(
            basic(
                gate,
                [
                    role,
                    _step(
                        "conditional-user-role",
                        "REQUIRED",
                        15,
                        authenticatorConfig="not-super-admin",
                    ),
                    _step(second, "REQUIRED", 20, flow=True),
                ],
            )
        )
        configs.append({"alias": MFA_ROLE, "config": {"condUserRole": MFA_ROLE, "negate": "false"}})
    return [*flows, *factor], configs


LOA_MAP = '{"1":1,"2":2}'  # ADR 0055: acr "1" = password, "2" = password + a real second factor


def add_loa(realm: dict, flows: list[dict], configs: list[dict]) -> None:
    """ADR 0055: the `acr` claim comes from the sign-in flow itself. The password step is the LEVEL 1
    conditional subflow, the second factor (the super-admin key or the standard factor) the LEVEL 2
    one (Keycloak's "Condition - Level of Authentication"). The token's `acr` is the level the user
    actually completed; nothing here assigns 2. A client's `default.acr.values` REQUESTS level 2 when it asks
    for nothing, and `minimum.acr.value` raises an explicit lower request (`acr_values=1`) to 2, so the second
    factor cannot be skipped by asking for level 1 (proved live: without it a portal client given
    `acr_values=1` returned a password-only acr 1 token, even for a user with OTP enrolled)."""
    forms = next(f for f in flows if f["alias"] == f"{FLOW} forms")
    steps = forms["authenticationExecutions"]
    password, rest = steps[0], steps[1:]
    level1, level2 = f"{FLOW} level 1", f"{FLOW} level 2"
    own_level2 = any(f["alias"] == f"{FLOW} level 2 super-admin key" for f in flows)

    def basic(alias: str, execs: list[dict]) -> dict:
        return {
            "alias": alias,
            "description": alias,
            "providerId": "basic-flow",
            "topLevel": False,
            "builtIn": False,
            "authenticationExecutions": execs,
        }

    def loa(level: int) -> dict:
        return _step(
            "conditional-level-of-authentication",
            "REQUIRED",
            10,
            authenticatorConfig=f"{FLOW}-loa-{level}",
        )

    for level in (1,) if own_level2 else (1, 2):
        configs.append(
            {
                "alias": f"{FLOW}-loa-{level}",
                "config": {"loa-condition-level": str(level), "loa-max-age": "36000"},
            }
        )
    flows.append(basic(level1, [loa(1), {**password, "priority": 20}]))
    if own_level2:  # optional mode: each level-2 flow carries its own LoA condition (see mfa_flows)
        forms["authenticationExecutions"] = [_step(level1, "CONDITIONAL", 10, flow=True), *rest]
    else:
        forms["authenticationExecutions"] = [
            _step(level1, "CONDITIONAL", 10, flow=True),
            _step(level2, "CONDITIONAL", 20, flow=True),
        ]
        flows.append(basic(level2, [loa(2), *rest]))
    realm.setdefault("attributes", {})["acr.loa.map"] = LOA_MAP
    realm.setdefault("clientScopes", []).append(
        {
            "name": "acr",
            "description": "acr claim from the level of authentication actually completed (ADR 0055)",
            "protocol": "openid-connect",
            "attributes": {"include.in.token.scope": "false", "display.on.consent.screen": "false"},
            "protocolMappers": [
                {
                    "name": "acr loa level",
                    "protocol": "openid-connect",
                    "protocolMapper": "oidc-acr-mapper",
                    "config": {
                        "id.token.claim": "true",
                        "access.token.claim": "true",
                        "introspection.token.claim": "true",
                    },
                }
            ],
        }
    )
    for client in realm.get("clients", []):
        client.setdefault("attributes", {}).update(
            {"acr.loa.map": LOA_MAP, "default.acr.values": "2", "minimum.acr.value": "2"}
        )
        scopes = client.setdefault("defaultClientScopes", [])
        if "acr" not in scopes:
            scopes.append("acr")


def harden(realm: dict, mfa: str = DEFAULT_MFA, webauthn_uv: bool = False) -> dict:
    """The deployed sign-in: password policy, and the second factor (see the module docstring).
    `webauthn_uv` adds WEBAUTHN_POLICY, only where a second factor is asked at all."""
    if mfa not in MFA_MODES:
        raise ValueError(f"--mfa must be one of {', '.join(MFA_MODES)}, got {mfa!r}")
    realm["passwordPolicy"] = PASSWORD_POLICY
    if mfa == "off":
        return realm
    flows, configs = mfa_flows(mfa)
    add_loa(realm, flows, configs)
    realm["authenticationFlows"] = flows  # Keycloak adds its own flows around these
    realm["authenticatorConfig"] = configs
    realm["browserFlow"] = FLOW
    if webauthn_uv:
        realm.update(WEBAUTHN_POLICY)
    if mfa == "admins":
        roles = realm.setdefault("roles", {}).setdefault("realm", [])
        roles.append(
            {
                "name": MFA_ROLE,
                "description": "Marker: holders sign in with a second factor",
            }
        )
        for role in roles:
            if role["name"] in MFA_ROLES:
                role["composite"] = True
                role["composites"] = {"realm": [MFA_ROLE]}
    return realm


def web_client_uris(origin: str, realm_text: str | None = None) -> dict[str, dict]:
    """The exact sign-in URIs of each portal client at `origin` (#795), read from the realm file so
    there is no second copy: {clientId: {redirectUris, webOrigins, postLogout}}. The realm is
    imported once, so harden_realm.py (deployed) and seed.sh (local) set these on every run."""
    text = realm_text if realm_text is not None else REALM.read_text(encoding="utf-8")
    clients = json.loads(text.replace(LOCAL_ORIGIN, origin.rstrip("/")))["clients"]
    return {
        c["clientId"]: {
            "redirectUris": c["redirectUris"],
            "webOrigins": c["webOrigins"],
            "postLogout": c["attributes"]["post.logout.redirect.uris"],
        }
        for c in clients
    }


def realm_flags(realm_text: str | None = None) -> dict[str, bool]:
    """The REALM_FLAGS values the realm file sets (#795 item 7); KeyError if one is missing."""
    text = realm_text if realm_text is not None else REALM.read_text(encoding="utf-8")
    realm = json.loads(text)
    return {name: bool(realm[name]) for name in REALM_FLAGS}


def portal_client_ids(realm_text: str | None = None) -> list[str]:
    """The portal clients of the realm file (sbam-admin, sbam-fde)."""
    text = realm_text if realm_text is not None else REALM.read_text(encoding="utf-8")
    return [c["clientId"] for c in json.loads(text)["clients"]]


def public_origin(origin: str) -> str:
    """`https://<host>[:port]`, or ValueError for anything else (a path, localhost, http)."""
    parts = urlsplit(origin)
    if (
        parts.scheme != "https"
        or not parts.netloc
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
    ):
        raise ValueError(f"origin must be https://<host> with no path, got {origin!r}")
    if parts.hostname in ("localhost", "127.0.0.1") or not re.fullmatch(
        r"[A-Za-z0-9.-]+(:\d+)?", parts.netloc
    ):
        raise ValueError(f"origin must be a public hostname, got {origin!r}")
    return f"https://{parts.netloc}"


def audit_event_types(realm_text: str | None = None) -> list[str]:
    """The event types the realm file records for audit (`enabledEventTypes`), in file order."""
    text = realm_text if realm_text is not None else REALM.read_text(encoding="utf-8")
    return [str(name) for name in json.loads(text)["enabledEventTypes"]]


def render(
    realm_text: str,
    origin: str,
    mfa: str = DEFAULT_MFA,
    smtp: dict[str, str] | None = None,
    webauthn_uv: bool = False,
) -> str:
    """Return the realm JSON text with the local origin replaced by `origin`, the sign-in of a
    deployed environment hardened (`harden`), and its mail server (`smtp_server`, #795): with one,
    the realm file's resetPasswordAllowed stands; without one, reset is off. The password never goes
    into this world-readable file: harden_realm.py sets it on the running realm."""
    rendered = realm_text.replace(LOCAL_ORIGIN, public_origin(origin))
    if "localhost" in rendered:
        raise ValueError(
            "the realm still references localhost after rendering; update LOCAL_ORIGIN handling"
        )
    realm = harden(json.loads(rendered), mfa, webauthn_uv)
    realm["loginTheme"] = LOGIN_THEME  # compose mounts the theme; the realm must select it (DIG-14)
    realm["accountTheme"] = ACCOUNT_THEME  # same theme, same reason, for the account console
    realm["resetPasswordAllowed"] = bool(realm.get("resetPasswordAllowed")) and smtp is not None
    if smtp is not None:
        realm["smtpServer"] = dict(smtp)
    return json.dumps(realm, indent=2) + "\n"  # fail here, not at import


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--origin",
        required=True,
        help="public portal origin, e.g. https://portal.example.com",
    )
    parser.add_argument(
        "--out",
        required=True,
        type=Path,
        help="file to write (world-readable: it holds no secrets)",
    )
    parser.add_argument(
        "--mfa",
        choices=MFA_MODES,
        default=DEFAULT_MFA,
        help="who signs in with a second factor: all users (default), admins only, or nobody",
    )
    parser.add_argument(
        "--webauthn-uv",
        action="store_true",
        help="opt in: require user verification for WebAuthn keys and name the RP 'BuLLM' "
        "(keys without a PIN or biometric stop working; see the MFA runbook)",
    )
    args = parser.parse_args(argv)
    try:
        smtp = smtp_server()
        text = render(
            REALM.read_text(encoding="utf-8"), args.origin, args.mfa, smtp, args.webauthn_uv
        )
    except ValueError as exc:
        print(f"render_realm: {exc}", file=sys.stderr)
        return 2
    args.out.write_text(text, encoding="utf-8")
    args.out.chmod(0o644)
    print(f"wrote {args.out}")
    if smtp is None:
        print(f"render_realm: {NO_SMTP}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
