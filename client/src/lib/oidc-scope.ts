import type { Portal } from "@/lib/landing";

/**
 * The OIDC scope each portal asks Keycloak for (DIG-8, ADR 0002 "Limits and follow-ups").
 *
 * The FDE portal asks for `organization` explicitly. Keycloak 26 then asks an FDE who belongs to two
 * organisations (tenants) which one to work in, and the token carries just that tenant. Without it the
 * `tenant_id` claim is absent for such a user, every tenant route answers 404, and "Your projects" shows
 * "Not found". A one-organisation FDE sees no extra page.
 *
 * The admin portal keeps Keycloak's default scopes: the super-admin belongs to no organisation.
 */
export const PORTAL_SCOPE: Record<Portal, string | undefined> = {
  admin: undefined,
  fde: "openid profile email organization",
};
