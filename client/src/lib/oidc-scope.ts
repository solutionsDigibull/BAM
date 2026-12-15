import type { Portal } from "@/lib/landing";

/**
 * The OIDC scope each portal asks Keycloak for (DIG-8, ADR 0002 "Limits and follow-ups").
 *
 * Neither portal asks for `organization`: tenant selection is the workspace picker (ADR 0053), the ONE
 * place a member of two tenants chooses. Keycloak shows its own organisation picker only when the client
 * requests `organization`, and under database routing the API ignores the token's `tenant_id` claim anyway
 * (main.py `trust_tenant_claim`), so a second picker would only ask the same question twice. Checked live
 * (Keycloak 26.8, MFA realm): without the scope the sign-in is still username page, password page, second
 * factor (acr 2); only Keycloak's organisation choice is gone. A member of two tenants has no `tenant_id`
 * claim until the workspace picker selects one; a one-tenant member's token carries it as before.
 */
export const PORTAL_SCOPE: Record<Portal, string | undefined> = {
  admin: undefined,
  fde: "openid profile email",
};
