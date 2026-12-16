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

import { MAX_LOGIN_HINT } from "@/lib/login-hint";

import { keycloakSignIn } from "./actions";
import { failureReference } from "./failure";

const form = (fields: Record<string, string>) => {
  const f = new FormData();
  for (const [k, v] of Object.entries(fields)) f.set(k, v);
  return f;
};

afterEach(() => vi.clearAllMocks());

// SEC-BUG-01 / SEC-14 (#1158): a username past the cap (a request that bypassed the field) never reaches Keycloak.
describe("the sign-in action refuses a too-long username (#1158)", () => {
  test.each(["fde", "admin"])(
    "test_1158_t02_%s_5000_characters_go_back_to_the_login",
    async (portal) => {
      await expect(keycloakSignIn(form({ portal, username: "a".repeat(5000) }))).rejects.toThrow(
        portal === "admin"
          ? "NEXT_REDIRECT /login?workspace=admin&error=UsernameTooLong"
          : "NEXT_REDIRECT /login?error=UsernameTooLong",
      );
      expect(signIn).not.toHaveBeenCalled();
    },
  );

  test("test_1158_t02_a_safe_callback_is_kept", async () => {
    await expect(
      keycloakSignIn(
        form({ portal: "fde", username: "a".repeat(300), callbackUrl: "/projects/x" }),
      ),
    ).rejects.toThrow("NEXT_REDIRECT /login?callbackUrl=%2Fprojects%2Fx&error=UsernameTooLong");
  });

  test("test_1158_t03_254_characters_is_sent_255_is_refused", async () => {
    expect(MAX_LOGIN_HINT).toBe(254);
    const longest = "a".repeat(254);
    await keycloakSignIn(form({ portal: "fde", username: longest }));
    expect(signIn).toHaveBeenCalledWith("keycloak-fde", expect.any(Object), {
      login_hint: longest,
      prompt: "login",
    });

    signIn.mockClear();
    await expect(
      keycloakSignIn(form({ portal: "fde", username: "a".repeat(255) })),
    ).rejects.toThrow("error=UsernameTooLong");
    expect(signIn).not.toHaveBeenCalled();
  });

  test("test_1158_a_too_long_username_is_not_logged_as_a_failed_sign_in", () => {
    const log = vi.spyOn(console, "error").mockImplementation(() => {});
    expect(failureReference("fde", "UsernameTooLong")).toBeUndefined();
    expect(log).not.toHaveBeenCalled();
    log.mockRestore();
  });
});
