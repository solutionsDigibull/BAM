// #1471 (DIG-16, DIG-17): the login card always makes Keycloak ask for the credentials (OIDC prompt=login), so a
// Keycloak SSO session left alive by a failed sign-out never signs the browser back in with only a username. The
// portal switch stays silent: it re-authorises a user who is already signed in.
import { afterEach, describe, expect, test, vi } from "vitest";

const { signIn, redirect } = vi.hoisted(() => ({
  signIn: vi.fn(),
  redirect: vi.fn((url: string) => {
    throw new Error(`NEXT_REDIRECT ${url}`);
  }),
}));

vi.mock("server-only", () => ({}));
vi.mock("@/auth", () => ({ signIn, signOut: vi.fn(), providerId: (p: string) => `keycloak-${p}` }));
vi.mock("next/navigation", () => ({ redirect, notFound: vi.fn() }));
vi.mock("next/headers", () => ({ cookies: async () => ({ delete: vi.fn() }) }));
vi.mock("@/lib/api-logout", () => ({ revokeApiSession: vi.fn() }));
vi.mock("@/lib/session", () => ({
  DEV_ROLES_COOKIE: "sbam_dev_roles",
  devAuthEnabled: () => false,
  keycloakEnabled: () => true,
  logoutHint: vi.fn(),
}));

import { keycloakSignIn, switchPortal } from "./actions";

const form = (fields: Record<string, string>) => {
  const f = new FormData();
  for (const [k, v] of Object.entries(fields)) f.set(k, v);
  return f;
};

afterEach(() => vi.clearAllMocks());

describe("#1471 a sign-in from the login card always asks Keycloak for the credentials", () => {
  test.each(["admin", "fde"])(
    "test_1471_t01_the_%s_login_card_sends_prompt_login_with_the_hint",
    async (portal) => {
      await keycloakSignIn(form({ portal, username: "admin" }));
      expect(signIn).toHaveBeenCalledWith(`keycloak-${portal}`, expect.any(Object), {
        login_hint: "admin",
        prompt: "login",
      });
    },
  );

  test("test_1471_t02_the_portal_switch_stays_silent", async () => {
    await switchPortal(form({ portal: "admin" }));
    expect(signIn).toHaveBeenCalledTimes(1);
    expect(signIn.mock.calls[0]).toHaveLength(2); // no authorisation params: no prompt, SSO answers
  });
});
