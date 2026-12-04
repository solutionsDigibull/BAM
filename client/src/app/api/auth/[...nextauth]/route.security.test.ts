import { NextRequest } from "next/server";
import { afterEach, describe, expect, it, vi } from "vitest";

const handlers = vi.hoisted(() => ({ GET: vi.fn(), POST: vi.fn() }));
vi.mock("@/auth", () => ({ handlers }));
vi.mock("@/lib/session", () => ({ keycloakEnabled: () => true }));
import { GET, POST } from "./route";

afterEach(() => vi.resetAllMocks());
describe("auth responses are private", () => {
  it("strips server tokens from the public session response and keeps cookie updates", async () => {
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
    expect(response.headers.get("referrer-policy")).toBe("no-referrer");
    expect(response.status).toBe(302);
  });
});
