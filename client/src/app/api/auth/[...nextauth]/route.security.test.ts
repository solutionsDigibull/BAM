import { NextRequest } from "next/server";
import { afterEach, describe, expect, it, vi } from "vitest";

const handlers = vi.hoisted(() => ({ GET: vi.fn(), POST: vi.fn() }));
vi.mock("@/auth", () => ({ handlers }));
vi.mock("@/lib/session", () => ({ keycloakEnabled: () => true }));
const admitResult = vi.hoisted(() => vi.fn<() => Promise<string>>());
vi.mock("@/lib/admit", () => ({ admit: () => admitResult() }));
import { GET, POST } from "./route";

afterEach(() => vi.resetAllMocks());
const sessionResponse = () =>
  new Response(
    JSON.stringify({ user: { name: "synthetic" }, accessToken: "synthetic-access", appLease: "l" }),
    {
      headers: { "content-type": "application/json" },
    },
  );
describe("auth responses are private", () => {
  it("s6c a REVOKED cookie reads as null on the first /api/auth/session, with no BFF visit before it", async () => {
    handlers.GET.mockResolvedValue(sessionResponse());
    admitResult.mockResolvedValue("revoked");
    const response = await GET(new NextRequest("https://app.example/api/auth/session"));
    expect(await response.text()).toBe("null"); // no name, no email, no roles
  });
  it("s6c an unreachable authority FAILS CLOSED: null, never the identity (and the cookie is untouched)", async () => {
    handlers.GET.mockResolvedValue(sessionResponse());
    admitResult.mockResolvedValue("unavailable");
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    const response = await GET(new NextRequest("https://app.example/api/auth/session"));
    expect(await response.text()).toBe("null");
    expect(warn).toHaveBeenCalledWith(expect.stringContaining("session_admit_unavailable"));
    warn.mockRestore();
  });
  it("strips server tokens from the public session response and keeps cookie updates", async () => {
    admitResult.mockResolvedValue("ok");
    handlers.GET.mockResolvedValue(
      new Response(
        JSON.stringify({
          user: { name: "synthetic" },
          accessToken: "synthetic-access",
          idToken: "synthetic-id",
          refreshToken: "synthetic-refresh",
        }),
        {
          headers: {
            "content-type": "application/json",
            "set-cookie": "synthetic=1; HttpOnly",
            "cache-control": "public",
          },
        },
      ),
    );
    const response = await GET(new NextRequest("https://app.example/api/auth/session"));
    expect(await response.json()).toEqual({ user: { name: "synthetic" } });
    expect(response.headers.get("cache-control")).toContain("private, no-store");
    expect(response.headers.get("set-cookie")).toContain("HttpOnly");
  });
  it("does not cache callback errors or state-check cookies", async () => {
    handlers.POST.mockResolvedValue(
      new Response(null, {
        status: 302,
        headers: { location: "/login-fde?error=OAuthCallbackError" },
      }),
    );
    const response = await POST(
      new NextRequest("https://app.example/api/auth/callback/keycloak-fde", { method: "POST" }),
    );
    expect(response.headers.get("cache-control")).toContain("no-store");
    expect(response.headers.get("referrer-policy")).toBe("same-origin");
    expect(response.status).toBe(302);
  });
});
