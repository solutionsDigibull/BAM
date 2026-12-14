import { NextRequest } from "next/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import { POST } from "./route";

const TOKEN = "a".repeat(43);
const request = (body: unknown = { token: TOKEN }, origin = "https://app.example") =>
  new NextRequest("https://app.example/api/invitations/accept", {
    method: "POST",
    headers: {
      host: "app.example",
      origin,
      "content-type": "application/json",
      authorization: "Bearer browser-supplied-fixture",
      cookie: "auth=fixture",
    },
    body: JSON.stringify(body),
  });
afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

describe("public invitation acceptance BFF", () => {
  it("forwards only the token to a fixed API route, without portal credentials or untrusted setup links", async () => {
    vi.stubEnv("AUTH_URL", "https://app.example");
    vi.stubEnv("SBAM_API_URL", "http://api.example");
    const fetcher = vi
      .fn()
      .mockResolvedValue(
        new Response(
          JSON.stringify({ state: "ACCEPTED", continue_url: "https://untrusted.example" }),
        ),
      );
    vi.stubGlobal("fetch", fetcher);
    const response = await POST(request());
    expect(await response.json()).toEqual({ state: "ACCEPTED" });
    const [url, init] = fetcher.mock.calls[0]!;
    expect(url).toBe("http://api.example/api/v1/invitations/accept");
    const headers = new Headers(init.headers);
    expect(headers.get("authorization")).toBeNull();
    expect(headers.get("cookie")).toBeNull();
    expect(JSON.parse(init.body)).toEqual({ token: TOKEN });
    expect(init.redirect).toBe("manual");
    expect(response.headers.get("cache-control")).toContain("no-store");
    expect(response.headers.get("referrer-policy")).toBe("no-referrer");
  });

  it("refuses cross-origin and malformed requests before contacting the API", async () => {
    const fetcher = vi.fn();
    vi.stubGlobal("fetch", fetcher);
    expect((await POST(request(undefined, "https://other.example"))).status).toBe(403);
    expect((await POST(request({ token: "bad" }))).status).toBe(404);
    expect((await POST(request({ token: "a".repeat(2000) }))).status).toBe(404);
    expect(fetcher).not.toHaveBeenCalled();
  });

  it("conceals invalid invitations and upstream internals, preserving only safe Retry-After", async () => {
    const fetcher = vi.fn();
    vi.stubGlobal("fetch", fetcher);
    fetcher.mockResolvedValueOnce(new Response("untrusted internal detail", { status: 404 }));
    expect((await POST(request())).status).toBe(404);
    fetcher.mockResolvedValueOnce(
      new Response("untrusted internal detail", { status: 429, headers: { "retry-after": "60" } }),
    );
    const limited = await POST(request());
    expect(limited.status).toBe(429);
    expect(limited.headers.get("retry-after")).toBe("60");
    expect(await limited.text()).not.toContain("untrusted");
    fetcher.mockRejectedValueOnce(new Error("fixture connection failure"));
    expect((await POST(request())).status).toBe(503);
  });
});
