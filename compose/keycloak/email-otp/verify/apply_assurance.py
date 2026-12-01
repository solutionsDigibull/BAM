"""Install the assurance flow on an existing realm without deleting its current flow."""

import argparse
import os
from copy import deepcopy
from importlib import util
from pathlib import Path
from urllib.parse import urlsplit

from realm_assurance import configure

LEVELS = {"sbam-admin": 2, "sbam-fde": 1}
FLOW = "bullm-browser-otp"


def apply(kc, harden):
    realm = kc.api("GET", "")
    clients = {}
    for name in LEVELS:
        matches = kc.api("GET", f"/clients?clientId={name}")
        exact = [client for client in matches if client["clientId"] == name]
        if len(exact) != 1:
            raise ValueError(f"Expected exactly one client named {name}")
        clients[name] = kc.api("GET", f"/clients/{exact[0]['id']}")
    original_clients = deepcopy(clients)
    desired = {"clients": list(clients.values())}
    configure(desired, LEVELS)
    definitions = {flow["alias"]: flow for flow in desired["authenticationFlows"]}
    configs = {config["alias"]: config for config in desired["authenticatorConfig"]}
    flows = {
        flow["alias"]: flow["id"] for flow in kc.api("GET", "/authentication/flows")
    }
    if FLOW not in flows:
        if definitions.keys() & flows.keys():
            raise ValueError("Assurance subflow alias already exists")
        root = definitions[FLOW]
        kc.api(
            "POST",
            "/authentication/flows",
            {key: root[key] for key in ("alias", "providerId", "topLevel", "builtIn")},
        )
        harden.fill(kc, definitions, configs, FLOW)
        flows = {
            flow["alias"]: flow["id"] for flow in kc.api("GET", "/authentication/flows")
        }
    if not harden.flow_matches(kc, definitions, FLOW):
        raise ValueError("Existing assurance flow differs from the expected definition")
    for alias, definition in definitions.items():
        executions = kc.api(
            "GET", f"/authentication/flows/{harden.quoted(alias)}/executions"
        )
        direct = [item for item in executions if item["level"] == 0]
        for execution, step in zip(
            direct, definition["authenticationExecutions"], strict=True
        ):
            if name := step.get("authenticatorConfig"):
                config_id = execution.get("authenticationConfig")
                if (
                    not config_id
                    or kc.api("GET", f"/authentication/config/{config_id}")["config"]
                    != configs[name]["config"]
                ):
                    raise ValueError(f"Assurance configuration differs for {name}")

    # Apply during a maintenance window. Keycloak validates minimum ACR against
    # the realm browser flow even when a client has an explicit override.
    if realm.get("browserFlow") != FLOW:
        kc.api("PUT", "", {"browserFlow": FLOW})
    if kc.api("GET", "").get("browserFlow") != FLOW:
        raise ValueError("Realm browser flow binding was not persisted")

    for name, client in clients.items():
        bindings = client.setdefault("authenticationFlowBindingOverrides", {})
        bindings["browser"] = flows[FLOW]
        if client != original_clients[name]:
            kc.api("PUT", f"/clients/{client['id']}", client)
        current = kc.api("GET", f"/clients/{client['id']}")
        if (
            current.get("authenticationFlowBindingOverrides", {}).get("browser")
            != flows[FLOW]
            or current.get("attributes", {}).get("minimum.acr.value")
            != str(LEVELS[name])
            or current.get("directAccessGrantsEnabled") is not False
            or current.get("implicitFlowEnabled") is not False
            or current.get("attributes", {}).get("pkce.code.challenge.method") != "S256"
            or not any(
                mapper.get("protocolMapper") == "oidc-acr-mapper"
                and mapper.get("config", {}).get("access.token.claim") == "true"
                and mapper.get("config", {}).get("id.token.claim") == "true"
                for mapper in current.get("protocolMappers", [])
            )
        ):
            raise ValueError(f"Assurance settings were not persisted for {name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--realm", default="bullm")
    parser.add_argument("--harden-module", type=Path, required=True)
    args = parser.parse_args()
    parsed = urlsplit(args.url)
    if (
        parsed.scheme != "https"
        or not parsed.netloc
        or parsed.username
        or parsed.query
        or parsed.fragment
    ):
        parser.error("--url must be an HTTPS Keycloak base URL")
    spec = util.spec_from_file_location("harden_realm", args.harden_module)
    if spec is None or spec.loader is None:
        parser.error("Could not load BAM's Keycloak hardening module")
    harden = util.module_from_spec(spec)
    spec.loader.exec_module(harden)
    # Use an already-issued operator token, rather than enabling a password grant.
    kc = harden.Admin.__new__(harden.Admin)
    kc.base = args.url.rstrip("/")
    kc.realm = harden.quoted(args.realm)
    kc.token = os.environ["BAM_KEYCLOAK_OPERATOR_TOKEN"]
    apply(kc, harden)


if __name__ == "__main__":
    main()
