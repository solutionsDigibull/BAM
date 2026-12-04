import { NextRequest } from "next/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

const session = vi.hoisted(() => vi.fn());
vi.mock("@/lib/session", () => ({ getSession: session }));
import { config, proxy } from "./proxy";

describe("protected navigation requires this browser's session", () => {
  beforeEach(() => {
    session.mockReset();
  });
  it("the same copied URL authenticates no new browser, even with token-like query values", async () => {
    const url = "https://app.example/projects?access_token=synthetic&session=synthetic";
    session.mockResolvedValueOnce({ roles: ["sbam-fde"] }).mockResolvedValueOnce(null);
    const existing = await proxy(new NextRequest(url));
    expect(existing.headers.get("x-middleware-next")).toBe("1");
    const separate = await proxy(new NextRequest(url));
    expect(separate.status).toBe(307);
    expect(new URL(separate.headers.get("location")!).pathname).toBe("/login");
    expect(new URL(separate.headers.get("location")!).searchParams.get("callbackUrl")).toBe(
      "/projects?session=synthetic",
    );
    expect(separate.headers.get("cache-control")).toContain("no-store");
  });
  it("Back/refresh request after local logout redirects before rendering", async () => {
    session.mockResolvedValue(null);
    const result = await proxy(new NextRequest("https://app.example/admin/projects"));
    expect(result.status).toBe(307);
    expect(result.headers.get("location")).toContain("/login?workspace=admin");
    expect(result.headers.get("x-middleware-next")).toBeNull();
  });
  it("a valid FDE browser cannot use a copied admin link", async () => {
    session.mockResolvedValue({ roles: ["sbam-fde"] });
    const result = await proxy(new NextRequest("https://app.example/admin/projects"));
    expect(result.status).toBe(403);
    expect(result.headers.get("cache-control")).toContain("private, no-store");
    expect(result.headers.get("referrer-policy")).toBe("no-referrer");
  });
});

it("prefetch headers cannot bypass the framework route guard", async () => {
  expect(config.matcher[0]).not.toHaveProperty("missing");
  session.mockResolvedValue(null);
  const response = await proxy(
    new NextRequest("https://app.example/admin/projects", {
      headers: { "next-router-prefetch": "1", purpose: "prefetch" },
    }),
  );
  expect(response.status).toBe(307);
  expect(response.headers.get("location")).toContain("/login?workspace=admin");
  expect(response.headers.get("cache-control")).toContain("no-store");
});
