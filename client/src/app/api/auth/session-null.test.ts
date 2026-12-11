import { describe, expect, it, vi } from "vitest";

const handlers = vi.hoisted(() => ({ GET: vi.fn(), POST: vi.fn() }));
vi.mock("@/auth", () => ({ handlers }));
vi.mock("@/lib/session", () => ({ keycloakEnabled: () => true }));
vi.mock("@/lib/admit", () => ({ admit: async () => "ok" })); // the central admit has its own tests
import { NextRequest } from "next/server";

import { GET } from "./[...nextauth]/route";

const session = (body: unknown) =>
  new Response(JSON.stringify(body), { headers: { "content-type": "application/json" } });

describe("/api/auth/session after the authority ended the session", () => {
  it("returns null (no name, email or roles) when the session carries an error", async () => {
    handlers.GET.mockResolvedValue(
      session({ user: { name: "N", email: "e@x" }, roles: [], error: "RefreshFailed" }),
    );
    const res = await GET(new NextRequest("https://app.example/api/auth/session"));
    expect(await res.json()).toBeNull();
  });
  it("a live session still has its tokens stripped", async () => {
    handlers.GET.mockResolvedValue(
      session({ user: { name: "N" }, roles: ["sbam-fde"], accessToken: "a", idToken: "i" }),
    );
    const body = await (await GET(new NextRequest("https://app.example/api/auth/session"))).json();
    expect(body.accessToken).toBeUndefined();
    expect(body.idToken).toBeUndefined();
    expect(body.user.name).toBe("N");
  });
});
