import { beforeEach, describe, expect, test, vi } from "vitest";

import { continueUrl } from "@/lib/login-routing";

// AUTH-04: an admin who types credentials at the neutral login is authenticated through the FDE client first and
// then continued into the admin workspace, which asks for credentials again. The second Keycloak page must at least
// arrive with the username filled in (`login_hint`), so the user retypes the password only. The hint is a pre-fill:
// it never carries authority, and anything unfit to be one is dropped.
const { config, signInMock } = vi.hoisted(() => ({
  config: {
    current: undefined as undefined | { callbacks: Record<string, (...a: never[]) => unknown> },
  },
  signInMock: vi.fn(),
}));
vi.mock("next-auth", () => ({
  default: (c: never) => {
    config.current = c;
    return { handlers: {}, auth: vi.fn(), signIn: signInMock, signOut: vi.fn() };
  },
  customFetch: Symbol("customFetch"),
}));
vi.mock("next-auth/providers/keycloak", () => ({ default: (c: unknown) => c }));
vi.mock("server-only", () => ({}));
vi.mock("@/lib/session", () => ({ keycloakEnabled: () => true }));

import "./auth";
import { GET } from "./app/(auth)/login/continue/route";

const token = (roles: string[]) =>
  `h.${Buffer.from(JSON.stringify({ realm_access: { roles } })).toString("base64url")}.s`;
const signInCallback = (account: unknown, profile: unknown) =>
  (config.current?.callbacks.signIn as (a: unknown) => unknown)({ account, profile });

describe("the continuation carries the account as a login hint (AUTH-04)", () => {
  test("auth04_t01_an_admin_refused_at_the_fde_client_is_continued_with_its_username", () => {
    const out = signInCallback(
      { provider: "keycloak-fde", access_token: token(["sbam-admin"]) },
      { preferred_username: "admin-a", email: "admin-a@sbam.test" },
    );
    expect(out).toBe("/login/continuing?workspace=admin&login_hint=admin-a");
  });

  test("auth04_t02_the_email_is_the_fallback_and_an_unfit_hint_is_dropped", () => {
    expect(
      signInCallback(
        { provider: "keycloak-fde", access_token: token(["sbam-admin"]) },
        { email: "a@b.test" },
      ),
    ).toBe("/login/continuing?workspace=admin&login_hint=a%40b.test");
    expect(continueUrl("admin", "two words")).toBe("/login/continuing?workspace=admin");
    expect(continueUrl("admin", "x".repeat(255))).toBe("/login/continuing?workspace=admin");
    expect(continueUrl("fde", undefined)).toBe("/login/continuing?workspace=fde");
  });

  test("auth04_t03_a_role_the_portal_may_enter_still_signs_in_and_no_role_is_still_refused", () => {
    expect(
      signInCallback({ provider: "keycloak-fde", access_token: token(["sbam-fde"]) }, {}),
    ).toBe(true);
    expect(
      String(signInCallback({ provider: "keycloak-fde", access_token: token([]) }, {})),
    ).toContain("error=NoRole");
  });
});

describe("/login/continue passes the hint to Keycloak", () => {
  beforeEach(() => {
    signInMock.mockReset();
  });
  const call = (qs: string) =>
    GET({
      url: "http://localhost:3100/login/continue",
      nextUrl: new URL(`http://localhost:3100/login/continue?${qs}`),
    } as never);

  test("auth04_t04_the_hint_is_a_login_hint_and_nothing_else_changes", async () => {
    await call("workspace=admin&login_hint=admin-a");
    expect(signInMock).toHaveBeenCalledWith(
      "keycloak-admin",
      { redirectTo: "/admin/projects" },
      { login_hint: "admin-a" },
    );
  });

  test("auth04_t05_no_or_unfit_hint_is_the_old_call_with_no_extra_parameters", async () => {
    await call("workspace=admin");
    await call(`workspace=admin&login_hint=${"x".repeat(300)}`);
    for (const c of signInMock.mock.calls) {
      expect(c[2]).toBeUndefined();
      expect(c[1]).toEqual({ redirectTo: "/admin/projects" });
    }
  });

  test("auth04_t06_the_hint_cannot_add_prompt_or_other_authorization_parameters", async () => {
    await call("workspace=fde&login_hint=bob&prompt=none&acr_values=2");
    expect(signInMock).toHaveBeenCalledWith(
      "keycloak-fde",
      { redirectTo: "/projects" },
      { login_hint: "bob" },
    );
  });
});
