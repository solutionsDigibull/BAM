"""Configure the tested portal assurance flows on a Keycloak realm export."""


def configure(realm: dict, portal_levels: dict[str, int]) -> None:
    if not portal_levels or any(
        type(level) is not int or level not in (1, 2)
        for level in portal_levels.values()
    ):
        raise ValueError("Fixture assurance levels must be exactly 1 or 2")
    clients = {client["clientId"]: client for client in realm["clients"]}
    if len(clients) != len(realm["clients"]):
        raise ValueError("Duplicate OIDC client identifier")
    if not portal_levels.keys() <= clients.keys():
        raise ValueError("Missing a required OIDC portal client")

    assurance = {
        "authenticationFlows": [
            {
                "alias": "bullm-browser-otp",
                "providerId": "basic-flow",
                "topLevel": True,
                "builtIn": False,
                "authenticationExecutions": [
                    {
                        "authenticator": "auth-username-password-form",
                        "requirement": "REQUIRED",
                        "priority": 10,
                        "authenticatorFlow": False,
                    },
                    {
                        "flowAlias": "bullm-email-assurance",
                        "requirement": "CONDITIONAL",
                        "priority": 20,
                        "authenticatorFlow": True,
                    },
                    {
                        "flowAlias": "bullm-admin-assurance",
                        "requirement": "CONDITIONAL",
                        "priority": 30,
                        "authenticatorFlow": True,
                    },
                ],
            },
            {
                "alias": "bullm-email-assurance",
                "providerId": "basic-flow",
                "topLevel": False,
                "builtIn": False,
                "authenticationExecutions": [
                    {
                        "authenticator": "conditional-level-of-authentication",
                        "requirement": "REQUIRED",
                        "priority": 10,
                        "authenticatorFlow": False,
                        "authenticatorConfig": "bullm-loa-1",
                    },
                    {
                        "authenticator": "bullm-email-otp",
                        "requirement": "REQUIRED",
                        "priority": 20,
                        "authenticatorFlow": False,
                    },
                ],
            },
            {
                "alias": "bullm-admin-assurance",
                "providerId": "basic-flow",
                "topLevel": False,
                "builtIn": False,
                "authenticationExecutions": [
                    {
                        "authenticator": "conditional-level-of-authentication",
                        "requirement": "REQUIRED",
                        "priority": 10,
                        "authenticatorFlow": False,
                        "authenticatorConfig": "bullm-loa-2",
                    },
                    {
                        "authenticator": "auth-otp-form",
                        "requirement": "REQUIRED",
                        "priority": 20,
                        "authenticatorFlow": False,
                        "userSetupAllowed": True,
                    },
                ],
            },
        ],
        "authenticatorConfig": [
            {
                "alias": "bullm-loa-1",
                "config": {"loa-condition-level": "1", "loa-max-age": "0"},
            },
            {
                "alias": "bullm-loa-2",
                "config": {"loa-condition-level": "2", "loa-max-age": "0"},
            },
        ],
    }
    for key, entries in assurance.items():
        aliases = {entry["alias"] for entry in entries}
        realm[key] = [
            entry for entry in realm.get(key, []) if entry["alias"] not in aliases
        ]
        realm[key].extend(entries)
    realm["browserFlow"] = "bullm-browser-otp"
    for client_id, level in portal_levels.items():
        client = clients[client_id]
        client["directAccessGrantsEnabled"] = False
        client["implicitFlowEnabled"] = False
        attributes = client.setdefault("attributes", {})
        attributes["minimum.acr.value"] = str(level)
        attributes["pkce.code.challenge.method"] = "S256"
        mappers = client.setdefault("protocolMappers", [])
        matching = [
            mapper
            for mapper in mappers
            if mapper["protocolMapper"] == "oidc-acr-mapper"
        ]
        if len(matching) == 1 and all(
            matching[0].get("config", {}).get(key) == "true"
            for key in ("access.token.claim", "id.token.claim")
        ):
            continue
        mappers[:] = [
            mapper
            for mapper in mappers
            if mapper["protocolMapper"] != "oidc-acr-mapper"
        ]
        mappers.append(
            {
                "name": "assurance",
                "protocol": "openid-connect",
                "protocolMapper": "oidc-acr-mapper",
                "config": {"access.token.claim": "true", "id.token.claim": "true"},
            }
        )
