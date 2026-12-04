import { readFileSync } from "node:fs";
import path from "node:path";

import { afterEach, describe, expect, it, vi } from "vitest";

import { pastMaxLifespan, SSO_IDLE_SECONDS, SSO_MAX_SECONDS } from "./session-lifetime";

// The Auth.js config, captured by a stand-in for NextAuth (the real one needs a request).
let config: {
  session?: { strategy?: string; maxAge?: number };
  callbacks: { jwt(arg: { token: Record<string, unknown>; account?: unknown }): Promise<unknown> };
};
vi.mock("next-auth", () => ({
  default: (c: typeof config) => {
    config = c;
    return { handlers: {}, auth: vi.fn(), signIn: vi.fn(), signOut: vi.fn() };
  },
  customFetch: Symbol("customFetch"),
}));
vi.mock("next-auth/providers/keycloak", () => ({ default: (o: unknown) => o }));

const realm = JSON.parse(
  readFileSync(path.resolve(__dirname, "../../../compose/keycloak/realm-bullm.json"), "utf-8"),
) as { ssoSessionIdleTimeout: number; ssoSessionMaxLifespan: number };

const NOW = 1_800_000_000;

describe("Auth.js session lifetime follows Keycloak SSO (#795 item 12)", () => {
  afterEach(() => vi.useRealTimers());

  it("795_c_t07 the lifetimes are the realm file's SSO idle and max values", () => {
    expect(SSO_IDLE_SECONDS).toBe(realm.ssoSessionIdleTimeout);
    expect(SSO_MAX_SECONDS).toBe(realm.ssoSessionMaxLifespan);
  });

  it("795_c_t08 the session is past its max lifespan exactly at the realm's limit", () => {
    expect(pastMaxLifespan(undefined, NOW)).toBe(false); // a session from before #795: Keycloak decides
    expect(pastMaxLifespan(NOW - SSO_MAX_SECONDS + 1, NOW)).toBe(false);
    expect(pastMaxLifespan(NOW - SSO_MAX_SECONDS, NOW)).toBe(true);
  });

  it("795_c_t09 Auth.js idles out with SSO and ends a session older than the SSO max", async () => {
    await import("@/auth");
    expect(config.session).toEqual({ strategy: "jwt", maxAge: realm.ssoSessionIdleTimeout });

    vi.useFakeTimers();
    vi.setSystemTime(NOW * 1000);
    const signedIn = (await config.callbacks.jwt({
      token: {},
      account: { provider: "keycloak-fde", access_token: undefined, expires_at: NOW + 300 },
    })) as Record<string, unknown>;
    expect(signedIn.signedInAt).toBe(NOW);

    const fresh = {
      ...signedIn,
      accessToken: "a",
      refreshToken: "r",
      expiresAt: NOW + 2 * SSO_MAX_SECONDS,
    };
    vi.setSystemTime((NOW + realm.ssoSessionMaxLifespan - 1) * 1000);
    expect(await config.callbacks.jwt({ token: fresh })).toBe(fresh); // still valid: untouched

    vi.setSystemTime((NOW + realm.ssoSessionMaxLifespan) * 1000);
    expect(await config.callbacks.jwt({ token: fresh })).toMatchObject({
      error: "RefreshFailed",
      accessToken: undefined,
      refreshToken: undefined,
    });
  });
});

it.each([undefined, NaN, Infinity, NOW + 1])(
  "invalid absolute anchor %s cannot refresh through Auth.js",
  async (signedInAt) => {
    await import("@/auth");
    vi.useFakeTimers();
    vi.setSystemTime(NOW * 1000);
    try {
      const result = await config.callbacks.jwt({
        token: {
          signedInAt,
          accessToken: "synthetic",
          refreshToken: "synthetic-refresh",
          expiresAt: NOW + 300,
        },
      });
      expect(result).toMatchObject({
        error: "RefreshFailed",
        accessToken: undefined,
        refreshToken: undefined,
      });
    } finally {
      vi.useRealTimers();
    }
  },
);
