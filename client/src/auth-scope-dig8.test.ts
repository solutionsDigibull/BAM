import { describe, expect, test, vi } from "vitest";

// DIG-8 / FDE-PRJ-14: one org picker only. The FDE portal does NOT ask Keycloak for `organization` (which would
// add Keycloak's picker in front of the workspace picker); an FDE in two tenants chooses once, in the workspace
// picker. The admin portal keeps Keycloak's default scopes.
const { providers } = vi.hoisted(() => ({ providers: [] as Record<string, unknown>[] }));

vi.mock("next-auth", () => ({
  default: () => ({ handlers: {}, auth: vi.fn(), signIn: vi.fn(), signOut: vi.fn() }),
  customFetch: Symbol("customFetch"),
}));
vi.mock("next-auth/providers/keycloak", () => ({
  default: (config: Record<string, unknown>) => {
    providers.push(config);
    return config;
  },
}));

import "./auth";

const provider = (id: string) => providers.find((p) => p.id === id);

describe("the portal's Keycloak scope (DIG-8)", () => {
  test("dig8_t02_the_fde_portal_does_not_request_the_organization_scope", () => {
    const scope = (provider("keycloak-fde")?.authorization as { params: { scope: string } }).params
      .scope;
    expect(scope.split(" ")).toEqual(["openid", "profile", "email"]);
    expect(scope.split(" ")).not.toContain("organization");
  });

  test("dig8_t03_the_admin_portal_keeps_the_default_scopes", () => {
    expect(provider("keycloak-admin")).toBeDefined();
    expect(provider("keycloak-admin")?.authorization).toBeUndefined();
  });
});
