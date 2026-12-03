# Provisioning ownership profile

The owned provisioning provider checks three managed user attributes:
`sbam_provisioning_operation` (canonical UUID), `sbam_provisioning_binding`
(lowercase SHA256 hex), and `sbam_provisioning_tenant` (canonical UUID or `internal`).
They identify an already authorized operation; knowing their values grants no access.

The canonical `compose/keycloak/realm-bullm.json` defines these optional, single-valued
attributes with Admin-context view/edit permissions. Ordinary accounts cannot manage
them. Existing accounts need no fabricated markers. No marker gets a token mapper.
Unmanaged attributes remain disabled by omitting `unmanagedAttributePolicy` (the
pinned API uses null/absence for Disabled; `DISABLED` is not a valid enum). The four built-in attribute definitions and
user-metadata group are preserved from pinned Keycloak26.8.0, including validators,
required roles and permissions.

The profile lives in one root `org.keycloak.userprofile.UserProfileProvider` component,
provider ID `declarative-user-profile`. Its `kc.user.profile.config` value is an array
containing one serialized UPConfig JSON string. Keycloak replaces the configured
profile; this is not an additive list. Dropping the built-ins can change required
profile behavior. Do not copy component IDs from a live realm.

## Existing realms

Startup import does not update a realm that already exists. This change performs no
automatic live update. An approved realm administrator must apply and verify the
policy using the supported `GET/PUT /admin/realms/{realm}/users/profile` API.

1. Use the existing approved administrative session, with credentials kept out of
   command arguments and logs. Read and retain the current UPConfig and versioned
   rollback configuration through the authorized administrative process.
2. Compare all existing attributes, groups, validators and permission settings with
   the reviewed deployment baseline. Refuse unexpected drift or an existing marker
   definition with different semantics. A deployed custom profile must be preserved
   and reviewed; do not replace it with the fresh-realm defaults indiscriminately.
3. Build the proposed complete UPConfig from that reviewed current configuration,
   preserving every existing approved field and adding the three reviewed marker
   definitions. Unmanaged attributes must remain disabled. Have a second reviewer
   compare the complete before/after policy before applying it.
4. PUT the complete approved profile, then GET it again and verify effective
   definitions. Confirm there is exactly one matching profile provider component.
   HTTP success alone does not establish persistence or end-user write denial.
5. In the approved acceptance environment, verify admin persistence, ordinary account
   read/write denial and normal allowed profile updates. Apply the same acceptance
   checks after recovery or a Keycloak upgrade. Do not exercise production users or
   rotate existing ownership markers as a test.

Profile permissions refer to the Admin/User execution contexts, not a custom realm
role named `admin`. They do not replace Admin REST authorization or establish a
least-privilege provisioning service account. No service-account grant is added here.

## Isolated acceptance

`server/tests/integration/test_provisioning_profile_keycloak.py` is explicitly opt-in.
Its fixture requires an already running, disposable canonical pinned image with label
`sbam.test.issue=1396` and exactly one loopback binding for container port8080. Supply
`PROFILE_TEST_CONTAINER`, `PROFILE_TEST_URL`, `PROFILE_TEST_ADMIN` and
`PROFILE_TEST_PASSWORD` through the synthetic test launcher environment.

The fixture checks container ownership, image identity and port binding before any
HTTP write. It creates uniquely named scratch realms and removes only those exact
names. It compares imported policy with the pinned runtime's default profile, checks
admin marker persistence/validation, performs PKCE end-user logins, attempts marker
injection/replacement/removal via Account REST, and verifies unchanged values through
an independent Admin read. An allowed name update proves that denial was not merely
an unauthenticated or globally forbidden request. Ordinary users must also fail Admin
REST writes. Never point this fixture at the user demo or a shared environment.

This profile policy is one prerequisite for consumer rollout. It does not activate
invitation endpoints, relay workers, privileged approval, authentication assurance
rollout, or Vault delivery. Passing this fixture is not an end-to-end provisioning claim.

Primary pinned sources: [provider implementation](https://github.com/keycloak/keycloak/blob/26.8.0/services/src/main/java/org/keycloak/userprofile/DeclarativeUserProfileProvider.java),
[default profile](https://github.com/keycloak/keycloak/blob/26.8.0/services/src/main/resources/org/keycloak/userprofile/config/keycloak-default-user-profile.json),
[Admin profile API](https://www.keycloak.org/docs-api/26.8.0/rest-api/index.html).
