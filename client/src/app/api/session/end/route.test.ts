import { NextRequest } from "next/server";
import { describe, expect, it, vi } from "vitest";

const terminateSession = vi.hoisted(() => vi.fn());
vi.mock("@/lib/end-session", () => ({ terminateSession }));
import { GET } from "./route";

describe("/api/session/end", () => {
  it("m1 the stale-cookie path redirects to /login with private headers instead of a 500 'immutable'", async () => {
    terminateSession.mockResolvedValue("/login");
    const res = await GET(new NextRequest("https://app.example/api/session/end"));
    expect(res.status).toBe(303);
    expect(new URL(res.headers.get("location")!).pathname).toBe("/login");
    expect(res.headers.get("cache-control")).toContain("no-store");
  });
  it("a cross-site navigation is refused", async () => {
    const res = await GET(
      new NextRequest("https://app.example/api/session/end", {
        headers: { "sec-fetch-site": "cross-site" },
      }),
    );
    expect(res.status).toBe(403);
  });
});
