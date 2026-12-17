"""A-18 (#438): the realm hardens sign-in for a deployed environment and leaves dev alone.

The structure is checked here. Whether Keycloak accepts it and enforces it is checked against a real
Keycloak in tests/integration/test_a18_keycloak_hardening.py.
"""

import copy
import importlib.util
import json
import re
from pathlib import Path
from typing import Any

import pytest

COMPOSE = Path(__file__).resolve().parents[3] / "compose"
spec = importlib.util.spec_from_file_location(
    "render_realm", COMPOSE / "keycloak" / "render_realm.py"
)
assert spec and spec.loader
render_realm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(render_realm)

SOURCE = (COMPOSE / "keycloak" / "realm-bullm.json").read_text(encoding="utf-8")
ORIGIN = "https://portal.example.com"
# Keycloak's own ids: an unknown one stops the server from starting (found the hard way).
POLICY_IDS = {"length", "passwordHistory", "notUsername", "notEmail", "passwordBlacklist"}
AUTHENTICATORS = {
    "auth-cookie",
    "identity-provider-redirector",
    "auth-username-password-form",
    "conditional-user-role",
    "auth-otp-form",
    "webauthn-authenticator",
    "conditional-user-configured",
    "conditional-credential",
    "conditional-level-of-authentication",  # ADR 0060: acr from the flow's real levels
    "organization",  # DIG-8: Keycloak's Organization Identity-First Login (the organisation picker)
}
LOA_FLOWS = {"browser-mfa level 1", "browser-mfa level 2"}


def realm(mfa: str = "admins") -> dict[str, Any]:
    return json.loads(render_realm.render(SOURCE, ORIGIN, mfa))  # type: ignore[no-any-return]


def policy(text: str) -> dict[str, str | None]:
    found: dict[str, str | None] = {}
    for part in text.split(" and "):
        name, _, arg = part.partition("(")
        found[name] = arg.rstrip(")") or None
    return found


def executions(r: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    return {f["alias"]: f["authenticationExecutions"] for f in r["authenticationFlows"]}


def test_a18_t01_the_committed_dev_realm_has_events_but_no_policy_and_no_mfa() -> None:
    dev = json.loads(SOURCE.replace("${WEB_PORT:3000}", "3000"))
    assert dev["eventsEnabled"] and dev["adminEventsEnabled"] and dev["adminEventsDetailsEnabled"]
    assert {"LOGIN_ERROR", "UPDATE_PASSWORD", "REMOVE_TOTP"} <= set(dev["enabledEventTypes"])
    assert "jboss-logging" in dev["eventsListeners"] and dev["eventsExpiration"] > 0
    assert not {"passwordPolicy", "authenticationFlows", "browserFlow"} & set(
        dev
    )  # seed users work


def test_a18_t02_the_rendered_realm_has_the_password_policy() -> None:
    got = policy(realm()["passwordPolicy"])
    assert set(got) == POLICY_IDS
    assert int(got["length"] or 0) >= 12 and int(got["passwordHistory"] or 0) >= 5
    assert got["passwordBlacklist"] == render_realm.BLACKLIST


FACTOR_FLOWS = {
    "browser-mfa second factor",
    "browser-mfa choose factor",
    "browser-mfa enrol factor",
    "browser-mfa super-admin key",
    # DIG-8: Keycloak's Organization step (identity-first, the organisation picker)
    "browser-mfa organization",
    "browser-mfa conditional organization",
}


def by_name(steps: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {e.get("authenticator") or e["flowAlias"]: e for e in steps}


def test_a18_t03_admins_mode_gates_the_second_factor_on_the_marker_role() -> None:
    r = realm("admins")
    assert r["browserFlow"] == "browser-mfa"
    steps = executions(r)
    assert (
        set(steps)
        == {"browser-mfa", "browser-mfa forms", "browser-mfa admins"} | FACTOR_FLOWS | LOA_FLOWS
    )
    gate = [
        e for e in steps["browser-mfa admins"] if e.get("authenticator") == "conditional-user-role"
    ]
    # every condition of the subflow must hold (ANDed): an admin role AND not the super-admin,
    # who has the stricter key-only flow below
    assert {e["authenticatorConfig"] for e in gate} == {"mfa-required", "not-super-admin"}
    assert all(e["requirement"] == "REQUIRED" for e in gate)
    assert (
        by_name(steps["browser-mfa admins"])["browser-mfa second factor"]["requirement"]
        == "REQUIRED"
    )
    level2 = by_name(steps["browser-mfa level 2"])
    assert level2["browser-mfa admins"]["requirement"] == "CONDITIONAL"
    assert level2["browser-mfa super-admin key"]["requirement"] == "CONDITIONAL"
    assert (
        by_name(steps["browser-mfa level 1"])["auth-username-password-form"]["requirement"]
        == "REQUIRED"
    )
    assert {c["alias"] for c in r["authenticatorConfig"]} == {
        "browser-mfa-loa-1",
        "browser-mfa-loa-2",
        "mfa-required",
        "mfa-required-no-factor-used",
        "super-admin-role",
        "not-super-admin",
    }


def test_a18_t03b_the_second_factor_offers_totp_and_a_key_and_enrols_totp() -> None:
    steps = executions(realm("admins"))
    second = by_name(steps["browser-mfa second factor"])
    assert second["browser-mfa choose factor"]["requirement"] == "CONDITIONAL"
    assert second["browser-mfa enrol factor"]["requirement"] == "CONDITIONAL"
    choose = by_name(steps["browser-mfa choose factor"])
    assert choose["conditional-user-configured"]["requirement"] == "REQUIRED"
    assert choose["webauthn-authenticator"]["requirement"] == "ALTERNATIVE"
    assert choose["auth-otp-form"]["requirement"] == "ALTERNATIVE"
    assert choose["webauthn-authenticator"]["priority"] < choose["auth-otp-form"]["priority"]
    enrol = by_name(steps["browser-mfa enrol factor"])
    # REQUIRED + user setup is the only shape that enrols; ALTERNATIVE would fail the sign-in
    assert enrol["auth-otp-form"]["requirement"] == "REQUIRED"
    assert enrol["auth-otp-form"]["userSetupAllowed"] is True
    assert enrol["conditional-credential"]["authenticatorConfig"] == "mfa-required-no-factor-used"


def test_a18_t03c_the_enrol_step_runs_only_when_no_second_factor_was_used() -> None:
    config = next(
        c
        for c in realm("admins")["authenticatorConfig"]
        if c["alias"] == "mfa-required-no-factor-used"
    )["config"]
    assert config["included"] == "false"  # true only when none of the credentials below was used
    assert set(config["credentials"].split("##")) == {"otp", "webauthn", "webauthn-passwordless"}


def test_a18_t04_only_the_two_admin_roles_include_the_marker() -> None:
    roles = {x["name"]: x for x in realm("admins")["roles"]["realm"]}
    assert roles["mfa-required"].get("composite") is not True
    composite = {n for n, x in roles.items() if x.get("composite")}
    assert composite == {"sbam-admin", "super-admin"}
    assert all(roles[n]["composites"] == {"realm": ["mfa-required"]} for n in composite)


def test_a18_t05_all_mode_asks_every_user_for_a_second_factor() -> None:
    r = realm("all")
    steps = executions(r)
    assert (
        set(steps)
        == {"browser-mfa", "browser-mfa forms", "browser-mfa standard factor"}
        | FACTOR_FLOWS
        | LOA_FLOWS
    )
    level1 = [e.get("authenticator") or e["flowAlias"] for e in steps["browser-mfa level 1"]]
    level2 = [e.get("authenticator") or e["flowAlias"] for e in steps["browser-mfa level 2"]]
    assert level1 == ["conditional-level-of-authentication", "auth-username-password-form"]
    assert level2 == [
        "conditional-level-of-authentication",
        "browser-mfa super-admin key",
        "browser-mfa standard factor",
    ]
    # Everyone who is not the super-admin takes the standard TOTP-or-key factor; the one role
    # condition only separates the super-admin (below), it never exempts anybody.
    standard = by_name(steps["browser-mfa standard factor"])
    assert standard["conditional-user-role"]["authenticatorConfig"] == "not-super-admin"
    assert standard["browser-mfa second factor"]["requirement"] == "REQUIRED"
    assert r["browserFlow"] == "browser-mfa"
    assert not any(x.get("composite") for x in r["roles"]["realm"])  # no marker needed


@pytest.mark.parametrize("mode", ["admins", "all"])
def test_a18_t05b_the_super_admin_signs_in_with_a_security_key_only(mode: str) -> None:
    steps = executions(realm(mode))
    key = by_name(steps["browser-mfa super-admin key"])
    assert key["conditional-user-role"]["authenticatorConfig"] == "super-admin-role"
    assert key["webauthn-authenticator"]["requirement"] == "REQUIRED"
    assert (
        key["webauthn-authenticator"]["userSetupAllowed"] is True
    )  # registers a key, never locked out
    assert "auth-otp-form" not in key  # phishing-resistant: no relayable code, no TOTP fallback
    configs = {c["alias"]: c["config"] for c in realm(mode)["authenticatorConfig"]}
    assert configs["super-admin-role"] == {"condUserRole": "super-admin", "negate": "false"}
    assert configs["not-super-admin"] == {"condUserRole": "super-admin", "negate": "true"}


def test_a18_t05c_default_is_password_signin_and_off_must_be_chosen() -> None:
    # Blue (2026-12-17): password sign-in for everyone, no optional factor; only the super-admin keeps a key.
    assert render_realm.DEFAULT_MFA == "password"
    default = json.loads(render_realm.render(SOURCE, ORIGIN))
    assert default["browserFlow"] == "browser-mfa"
    assert "browser-mfa standard factor" not in {f["alias"] for f in default["authenticationFlows"]}


def level_conditions(r: dict[str, Any]) -> list[tuple[str, str]]:
    """(flow, level) of every Level-of-Authentication condition execution in the browser flow."""
    configs = {c["alias"]: c["config"] for c in r["authenticatorConfig"]}
    return [
        (flow, configs[e["authenticatorConfig"]]["loa-condition-level"])
        for flow, steps in executions(r).items()
        for e in steps
        if e.get("authenticator") == "conditional-level-of-authentication"
    ]


def test_password_mode_has_one_level_condition_per_level_and_no_optional_factor() -> None:
    # Keycloak builds its acr->level map from every level condition and answers discovery 500
    # ("Duplicate key 2") when two share a level: never render two.
    r = realm("password")
    levels = [lvl for _, lvl in level_conditions(r)]
    assert sorted(levels) == ["1", "2"]
    aliases = {f["alias"] for f in r["authenticationFlows"]}
    assert "browser-mfa level 2 optional factor" not in aliases
    assert not any(a.endswith("-loa-2-user") for a in {c["alias"] for c in r["authenticatorConfig"]})
    # every configured level condition is referenced by an execution (no orphan level-2 config)
    used = {e.get("authenticatorConfig") for st in executions(r).values() for e in st}
    loa = {c["alias"] for c in r["authenticatorConfig"] if "loa-condition-level" in c["config"]}
    assert loa <= used


def test_password_mode_keeps_the_super_admin_key_rule() -> None:
    flows = executions(realm("password"))
    key = flows["browser-mfa level 2 super-admin key"]
    assert any(e.get("authenticator") == "webauthn-authenticator" and e.get("userSetupAllowed") for e in key)
    assert not any(e.get("authenticator") == "auth-otp-form" for e in key)
    forms = {e.get("flowAlias") for e in flows["browser-mfa forms"]}
    assert "browser-mfa level 2 super-admin key" in forms


def test_optional_mfa_never_enrols_a_normal_user_and_keeps_step_up() -> None:
    r = realm("optional")
    flows = {f["alias"]: f["authenticationExecutions"] for f in r["authenticationFlows"]}
    user = flows["browser-mfa level 2 optional factor"]
    auth = {e["authenticator"]: e for e in user if "authenticator" in e}
    # the level-2 flow only runs for a user who already HAS a factor (conditions are ANDed with LoA 2)
    assert auth["conditional-user-configured"]["requirement"] == "REQUIRED"
    assert "conditional-level-of-authentication" in auth  # a password-only sign-in stays acr 1
    assert not any(e.get("userSetupAllowed") for e in user)  # nobody is sent to enrol
    # the standard-user path has no enrolment flow reachable from the browser flow
    reachable = {e.get("flowAlias") for e in flows["browser-mfa forms"]}
    assert "browser-mfa enrol factor" not in reachable and "browser-mfa standard factor" not in reachable
    # the super-admin keeps the key-only rule (not part of this policy change)
    assert any(e.get("userSetupAllowed") for e in flows["browser-mfa level 2 super-admin key"])


def test_a18_t06_off_mode_keeps_the_stock_browser_flow() -> None:
    r = realm("off")
    assert "passwordPolicy" in r
    assert not {"authenticationFlows", "browserFlow", "authenticatorConfig"} & set(r)


def test_a18_t07_every_step_is_a_known_keycloak_authenticator() -> None:
    for mode in ("admins", "all"):
        used = {
            e["authenticator"]
            for steps in executions(realm(mode)).values()
            for e in steps
            if "authenticator" in e
        }
        assert used <= AUTHENTICATORS, used - AUTHENTICATORS


def test_a18_t08_a_bad_mode_is_refused_and_rendering_changes_nothing_else() -> None:
    with pytest.raises(ValueError, match="--mfa"):
        render_realm.render(SOURCE, ORIGIN, "sometimes")
    before = copy.deepcopy(json.loads(SOURCE.replace("${WEB_PORT:3000}", "3000")))
    render_realm.render(SOURCE, ORIGIN, "admins")
    assert before == json.loads(SOURCE.replace("${WEB_PORT:3000}", "3000"))
    assert "localhost" not in render_realm.render(SOURCE, ORIGIN, "admins")


def test_a18_t09_the_cli_takes_the_mode(tmp_path: Path) -> None:
    out = tmp_path / "realm.json"
    assert render_realm.main(["--origin", ORIGIN, "--out", str(out), "--mfa", "all"]) == 0
    assert "browser-mfa admins" not in out.read_text()
    assert render_realm.main(["--origin", ORIGIN, "--out", str(out), "--mfa", "off"]) == 0
    assert "browserFlow" not in out.read_text()


def test_a18_t10_the_blacklist_is_mounted_where_keycloak_reads_it() -> None:
    deploy = (COMPOSE / "compose.deploy.yaml").read_text(encoding="utf-8")
    mount = re.search(
        r"- \./keycloak/password-blacklist\.txt:(/opt/keycloak/data/password-blacklists/\S+):ro",
        deploy,
    )
    assert mount, "compose.deploy.yaml must mount the blacklist the policy names"
    assert mount.group(1).endswith("/" + render_realm.BLACKLIST)


def test_a18_t11_the_blacklist_file_is_usable() -> None:
    entries = (
        (COMPOSE / "keycloak" / "password-blacklist.txt").read_text(encoding="utf-8").split("\n")
    )
    entries = [e for e in entries if e]
    assert len(entries) > 400 and len(set(entries)) == len(entries)
    assert all(
        len(e) >= 12 and e.isascii() and e == e.lower() for e in entries
    )  # length(12) refuses shorter


# --- the rendered realm holds no secret (the rules test_e2_1_t08 pins for the committed file) -----

# test_keycloak_realm.test_e2_1_t08 forbids these key names in the committed file; the rendered one
# also adds flows, configs and the mail server, so private key material is named as well.
SECRET_KEYS = {
    "credentials",
    "secret",
    "clientsecret",
    "password",
    "hashediterations",
    "privatekey",
    "smtppassword",
}
# The one key above that is not a secret: a flow condition's list of credential TYPE names.
CREDENTIAL_TYPES = "otp##webauthn##webauthn-passwordless"
SMTP_ENV = {
    "SBAM_SMTP_HOST": "smtp.example.test",
    "SBAM_SMTP_FROM": "bam@example.test",
    "SBAM_SMTP_USER": "mailer",
    "SBAM_SMTP_PASSWORD": "SYNTHETIC-SMTP-PASSWORD-DO-NOT-LEAK",
}


STEP_KEYS = {
    "authenticator",
    "flowAlias",
    "authenticatorConfig",
    "requirement",
    "priority",
    "authenticatorFlow",
    "userSetupAllowed",
}


def walk(node: object, path: str = "") -> list[tuple[str, object]]:
    out: list[tuple[str, object]] = [(path, node)]
    if isinstance(node, dict):
        for k, v in node.items():
            out += walk(v, f"{path}.{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            out += walk(v, f"{path}[{i}]")
    return out


@pytest.mark.parametrize("with_smtp", [False, True])
@pytest.mark.parametrize("mfa", ["admins", "all", "off"])
def test_the_rendered_realm_holds_no_secret(mfa: str, with_smtp: bool) -> None:
    smtp = render_realm.smtp_server(SMTP_ENV) if with_smtp else None
    text = render_realm.render(SOURCE, ORIGIN, mfa, smtp)
    rendered = json.loads(text)
    assert "users" not in rendered and "organizations" not in rendered
    assert "SYNTHETIC-SMTP-PASSWORD" not in text  # the password only ever reaches the live realm
    if with_smtp:
        assert rendered["smtpServer"]["user"] == "mailer"
        assert "password" not in rendered["smtpServer"]
    assert "change-me" not in text
    for path, value in walk(rendered):
        key = path.rsplit(".", 1)[-1].lower()
        if key in SECRET_KEYS:
            # the single exception is a list of credential TYPE names in an authenticator config
            assert re.fullmatch(r"\.authenticatorConfig\[\d+\]\.config\.credentials", path), path
            assert value == CREDENTIAL_TYPES, path


@pytest.mark.parametrize("mfa", ["admins", "all", "off"])
def test_the_rendered_realm_has_no_key_provider_and_only_the_profile_component(mfa: str) -> None:
    # Keycloak generates a realm's keys itself; a KeyProvider component would carry key material
    rendered = realm(mfa)
    assert set(rendered["components"]) == {"org.keycloak.userprofile.UserProfileProvider"}
    assert "org.keycloak.keys.KeyProvider" not in rendered["components"]


@pytest.mark.parametrize("mfa", ["admins", "all"])
def test_no_flow_or_config_value_looks_like_a_secret(mfa: str) -> None:
    # configs and flow steps hold role names, booleans and credential type names, nothing else
    r = realm(mfa)
    for config in r["authenticatorConfig"]:
        assert set(config) == {"alias", "config"}
        for value in config["config"].values():
            assert re.fullmatch(r"[A-Za-z0-9#_-]+", value), config["alias"]
    for flow in r["authenticationFlows"]:
        for step in flow["authenticationExecutions"]:
            assert set(step) <= STEP_KEYS


def test_adr0055_acr_comes_from_the_flow_never_a_static_claim() -> None:
    r = realm("all")
    assert r["attributes"]["acr.loa.map"] == '{"1":1,"2":2}'
    scope = next(c for c in r["clientScopes"] if c["name"] == "acr")
    assert [m["protocolMapper"] for m in scope["protocolMappers"]] == ["oidc-acr-mapper"]
    for client in r["clients"]:
        assert "acr" in client["defaultClientScopes"]
        assert client["attributes"]["acr.loa.map"] == '{"1":1,"2":2}'
        # default.acr.values only REQUESTS level 2 so the second-factor subflow always runs
        assert client["attributes"]["default.acr.values"] == "2"
        for mapper in client.get("protocolMappers", []):
            assert mapper["protocolMapper"] != "oidc-hardcoded-claim" or (
                mapper["config"].get("claim.name") != "acr"
            )
    steps = executions(r)
    assert (
        by_name(steps["browser-mfa level 1"])["conditional-level-of-authentication"][
            "authenticatorConfig"
        ]
        == "browser-mfa-loa-1"
    )
    assert (
        by_name(steps["browser-mfa level 2"])["conditional-level-of-authentication"][
            "authenticatorConfig"
        ]
        == "browser-mfa-loa-2"
    )


@pytest.mark.parametrize("mode", ["admins", "all"])
def test_dig8_the_organization_picker_comes_first_as_in_keycloaks_own_flow(mode: str) -> None:
    """DIG-8: a member of two organisations is asked which one to work in. Only Keycloak's own
    Organization step does that, and only ahead of the forms (identity-first)."""
    steps = executions(realm(mode))
    top = sorted(steps["browser-mfa"], key=lambda e: e["priority"])
    assert top[0] == {
        "flowAlias": "browser-mfa organization",
        "requirement": "ALTERNATIVE",
        "priority": 5,
        "authenticatorFlow": True,
        "userSetupAllowed": False,
    }
    assert [e.get("authenticator") or e["flowAlias"] for e in top[1:]] == [
        "auth-cookie",
        "identity-provider-redirector",
        "browser-mfa forms",
    ]
    [conditional] = steps["browser-mfa organization"]
    assert (conditional["flowAlias"], conditional["requirement"]) == (
        "browser-mfa conditional organization",
        "CONDITIONAL",
    )
    picker = by_name(steps["browser-mfa conditional organization"])
    assert picker["conditional-user-configured"]["requirement"] == "REQUIRED"
    assert picker["organization"]["requirement"] == "ALTERNATIVE"
    # nothing organisation-related follows the password: Keycloak refuses that sign-in
    assert "organization" not in by_name(steps["browser-mfa forms"])


def test_optional_mode_has_no_organization_step_so_login_is_one_page() -> None:
    """With an Organization in the realm Keycloak's organization step makes every sign-in identity-first
    (username page, then password page, proved on a scratch Keycloak 26.8). The workspace picker (ADR 0053) is
    the only tenant picker, so `optional` leaves that step out and the password form stays one page."""
    r = realm("optional")
    aliases = {f["alias"] for f in r["authenticationFlows"]}
    assert "browser-mfa organization" not in aliases
    top = next(f for f in r["authenticationFlows"] if f["alias"] == "browser-mfa")
    assert all(e.get("flowAlias") != "browser-mfa organization" for e in top["authenticationExecutions"])
    forms = next(f for f in r["authenticationFlows"] if f["alias"] == "browser-mfa level 1")
    assert any(e.get("authenticator") == "auth-username-password-form" for e in forms["authenticationExecutions"])
