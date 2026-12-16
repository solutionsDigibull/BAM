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

import { keycloakSignIn, verifyAdminApproval, verifyAdminMasters } from "./actions";
import { failureReference } from "./failure";

const form = (fields: Record<string, string>) => {
  const f = new FormData();
  for (const [k, v] of Object.entries(fields)) f.set(k, v);
  return f;
};

afterEach(() => vi.clearAllMocks());

test("approval verification always uses the admin client with fresh acr-2, with a fixed return path", async () => {
  await verifyAdminApproval();
  expect(signIn).toHaveBeenCalledWith(
    "keycloak-admin",
    { redirectTo: "/admin/users" },
    { acr_values: "2", max_age: "0", prompt: "login" },
  );
});

test.each([
  "/admin/masters/tenant/rules",
  "https://evil.example/",
  "/projects/other",
  "/admin/masters-evil",
])("masters verification restricts its return path: %s", async (returnTo) => {
  await verifyAdminMasters(form({ returnTo }));
  expect(signIn).toHaveBeenCalledWith(
    "keycloak-admin",
    { redirectTo: returnTo === "/admin/masters/tenant/rules" ? returnTo : "/admin/masters" },
    { acr_values: "2", max_age: "0", prompt: "login" },
  );
});

// BUG-01 / TC-06 (#1109): a form sent without JavaScript must not reach Keycloak with an empty username.
describe("the Keycloak sign-in action refuses a blank username (#1109)", () => {
  test.each([
    ["fde", ""],
    ["fde", "   "],
    ["admin", ""],
  ])("test_1109_t04_%s_portal_with_%j_goes_back_to_its_login", async (portal, username) => {
    await expect(keycloakSignIn(form({ portal, username }))).rejects.toThrow(
      portal === "admin"
        ? "NEXT_REDIRECT /login?workspace=admin&error=UsernameRequired"
        : "NEXT_REDIRECT /login?error=UsernameRequired",
    );
    expect(signIn).not.toHaveBeenCalled();
  });

  test("test_1109_t04_a_missing_field_goes_back_too", async () => {
    await expect(keycloakSignIn(form({ portal: "fde" }))).rejects.toThrow(
      "NEXT_REDIRECT /login?error=UsernameRequired",
    );
    expect(signIn).not.toHaveBeenCalled();
  });

  test("test_1109_t04_a_safe_callback_is_kept_an_unsafe_one_dropped", async () => {
    await expect(
      keycloakSignIn(form({ portal: "fde", username: "", callbackUrl: "/projects/x" })),
    ).rejects.toThrow("NEXT_REDIRECT /login?callbackUrl=%2Fprojects%2Fx&error=UsernameRequired");
    await expect(
      keycloakSignIn(form({ portal: "fde", username: "", callbackUrl: "https://evil.example/" })),
    ).rejects.toThrow(/^NEXT_REDIRECT \/login\?error=UsernameRequired$/);
  });

  test("test_1109_t03_a_username_still_goes_to_keycloak_as_the_hint", async () => {
    await keycloakSignIn(form({ portal: "fde", username: "fde-a1" }));
    expect(redirect).not.toHaveBeenCalled();
    expect(signIn).toHaveBeenCalledWith(
      "keycloak-fde",
      expect.objectContaining({ redirectTo: expect.any(String) }),
      { login_hint: "fde-a1", prompt: "login" },
    );
  });

  test("test_1109_a_blank_username_is_not_logged_as_a_failed_sign_in", () => {
    const log = vi.spyOn(console, "error").mockImplementation(() => {});
    expect(failureReference("fde", "UsernameRequired")).toBeUndefined();
    expect(log).not.toHaveBeenCalled();
    expect(failureReference("fde", "Configuration")).toMatch(/^[0-9a-f-]{36}$/);
    log.mockRestore();
  });
});
