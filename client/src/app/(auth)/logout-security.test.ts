import { afterEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  clear: vi.fn(),
  hint: vi.fn(),
  remove: vi.fn(),
  revoke: vi.fn(),
  redirect: vi.fn((url: string) => {
    throw new Error(`REDIRECT ${url}`);
  }),
}));
vi.mock("@/auth", () => ({ signIn: vi.fn(), providerId: (p: string) => p, signOut: mocks.clear }));
vi.mock("next/navigation", () => ({ redirect: mocks.redirect, notFound: vi.fn() }));
vi.mock("next/headers", () => ({ cookies: async () => ({ delete: mocks.remove }) }));
vi.mock("@/lib/api-logout", () => ({ revokeApiSession: mocks.revoke }));
vi.mock("@/lib/session", () => ({
  DEV_ROLES_COOKIE: "dev",
  devAuthEnabled: () => false,
  keycloakEnabled: () => true,
  logoutHint: mocks.hint,
}));
import { signOut, signOutEverywhere } from "./actions";

afterEach(() => {
  vi.resetAllMocks();
  vi.unstubAllEnvs();
});
describe("logout local clearance", () => {
  it("clears Auth.js even when the IdP token is absent", async () => {
    mocks.hint.mockResolvedValue({});
    await expect(signOut()).rejects.toThrow("REDIRECT /login");
    expect(mocks.clear).toHaveBeenCalledWith({ redirect: false });
    expect(mocks.revoke).toHaveBeenCalledWith(undefined, expect.any(String));
  });
  it("without an id token Keycloak's SSO session is STILL ended (client_id form), never left alive", async () => {
    vi.stubEnv("KEYCLOAK_ISSUER", "https://idp.example/realms/bullm");
    vi.stubEnv("AUTH_URL", "https://app.example");
    mocks.hint.mockResolvedValue({ portal: "admin", accessToken: "access" });
    await expect(signOut()).rejects.toThrow("REDIRECT https://idp.example/");
    const target = new URL(mocks.redirect.mock.calls[0]![0]);
    expect(target.searchParams.get("client_id")).toBe("sbam-admin");
    expect(target.searchParams.get("id_token_hint")).toBeNull();
    expect(target.searchParams.get("post_logout_redirect_uri")).toBe(
      "https://app.example/login-admin",
    );
  });
  it("clears Auth.js even if session decoding fails, without reporting success", async () => {
    mocks.hint.mockRejectedValue(new Error("synthetic decode failure"));
    await expect(signOut()).rejects.toThrow("synthetic decode failure");
    expect(mocks.clear).toHaveBeenCalledWith({ redirect: false });
    expect(mocks.redirect).not.toHaveBeenCalled();
  });
  it("clears locally before remote work and preserves RP-initiated logout", async () => {
    vi.stubEnv("KEYCLOAK_ISSUER", "https://idp.example/realms/bullm");
    vi.stubEnv("AUTH_URL", "https://app.example");
    mocks.hint.mockResolvedValue({
      portal: "admin",
      idToken: "synthetic-id",
      accessToken: "synthetic-access",
    });
    mocks.revoke.mockResolvedValue(false);
    await expect(signOut()).rejects.toThrow("REDIRECT https://idp.example/");
    expect(mocks.clear.mock.invocationCallOrder[0]).toBeLessThan(
      mocks.revoke.mock.invocationCallOrder[0]!,
    );
    const target = new URL(mocks.redirect.mock.calls[0]![0]);
    expect(target.searchParams.get("post_logout_redirect_uri")).toBe(
      "https://app.example/login-admin",
    );
    expect(target.searchParams.get("id_token_hint")).toBe("synthetic-id");
  });
  it("sign out everywhere asks the API to end ALL the account's sessions, then still ends SSO", async () => {
    vi.stubEnv("KEYCLOAK_ISSUER", "https://idp.example/realms/bullm");
    vi.stubEnv("AUTH_URL", "https://app.example");
    mocks.hint.mockResolvedValue({ portal: "fde", idToken: "id", accessToken: "access" });
    mocks.revoke.mockResolvedValue(true);
    await expect(signOutEverywhere()).rejects.toThrow("REDIRECT https://idp.example/");
    expect(mocks.revoke).toHaveBeenCalledWith("access", expect.any(String), undefined, true);
    expect(mocks.clear).toHaveBeenCalledWith({ redirect: false }); // local session cleared too
    expect(new URL(mocks.redirect.mock.calls[0]![0]).searchParams.get("id_token_hint")).toBe("id");
  });
  it("a plain sign out does not ask for the account-wide revocation", async () => {
    mocks.hint.mockResolvedValue({ accessToken: "access" });
    await expect(signOut()).rejects.toThrow("REDIRECT /login");
    expect(mocks.revoke).toHaveBeenCalledWith("access", expect.any(String));
  });
});
