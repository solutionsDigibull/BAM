import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const session = vi.hoisted(() => vi.fn());
vi.mock("@/lib/session", () => ({ getSession: session }));
import { config, proxy } from "./proxy";

describe("issuing portal boundary before protected rendering", () => {
  afterEach(() => vi.unstubAllEnvs());
  it.each([
    ["admin", "/projects", "fde"],
    ["fde", "/admin/users", "admin"],
  ])(
    "refuses %s client navigation into %s before any page or API runs",
    async (active, path, desired) => {
      vi.stubEnv("KEYCLOAK_ISSUER", "https://idp.example");
      vi.stubEnv("AUTH_SECRET", "fixture");
      session.mockResolvedValue({ roles: ["sbam-admin", "sbam-fde"], portal: active });
      const out = await proxy(new NextRequest(`https://app.example${path}`));
      expect(out.status).toBe(403);
      const html = await out.text();
      const destination = new URL(
        /href="([^"]+)"/.exec(html)![1]!.replaceAll("&amp;", "&"),
        "https://app.example",
      );
      expect(destination.pathname).toBe("/login");
      expect(destination.searchParams.get("workspace") ?? "fde").toBe(desired);
      expect(destination.searchParams.get("callbackUrl")).toBe(path);
      expect(out.headers.get("x-middleware-next")).toBeNull();
    },
  );
  it("the root retains a dual-role account's issuing client", async () => {
    vi.stubEnv("KEYCLOAK_ISSUER", "https://idp.example");
    vi.stubEnv("AUTH_SECRET", "fixture");
    session.mockResolvedValue({ roles: ["sbam-admin", "sbam-fde"], portal: "fde" });
    const out = await proxy(new NextRequest("https://app.example/"));
    expect(new URL(out.headers.get("location")!).pathname).toBe("/projects");
  });
});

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
    // fixed text only: nothing of the requested admin page, and the nonce is the request's own
    const html = await result.text();
    expect(html).toContain("The Admin portal needs the sbam-admin role.");
    expect(html).not.toMatch(/ag-grid|__next|<script/);
    expect(result.headers.get("content-type")).toContain("text/html");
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

describe("tenant workspace selection gate (WORKSPACE_SELECTION=on)", () => {
  const T = "0f8fad5b-d9cb-469f-a165-70867728950e";
  const ctx = (exp: number) => `${btoa(JSON.stringify({ tid: T, exp })).replace(/=+$/, "")}.sig`;
  beforeEach(() => {
    session.mockReset();
    session.mockResolvedValue({ roles: ["sbam-fde"] });
    vi.stubEnv("WORKSPACE_SELECTION", "on");
  });
  afterEach(() => vi.unstubAllEnvs());

  it("a signed-in browser with no live context is sent to the picker before rendering", async () => {
    const none = await proxy(new NextRequest("https://app.example/projects"));
    expect(new URL(none.headers.get("location")!).pathname).toBe("/workspace");
    const expired = await proxy(
      new NextRequest("https://app.example/projects", { headers: { cookie: `bam-ws=${ctx(1)}` } }),
    );
    expect(new URL(expired.headers.get("location")!).pathname).toBe("/workspace");
    const garbage = await proxy(
      new NextRequest("https://app.example/projects", { headers: { cookie: "bam-ws=junk" } }),
    );
    expect(new URL(garbage.headers.get("location")!).pathname).toBe("/workspace");
  });

  it("a live context lets the portal render; the API still verifies it on every request", async () => {
    const future = Math.floor(Date.now() / 1000) + 300;
    const ok = await proxy(
      new NextRequest("https://app.example/projects", {
        headers: { cookie: `bam-ws=${ctx(future)}` },
      }),
    );
    expect(ok.headers.get("x-middleware-next")).toBe("1");
  });

  it("the internal super-admin channel is never sent to the customer workspace picker", async () => {
    session.mockResolvedValue({ roles: ["super-admin"] });
    const out = await proxy(new NextRequest("https://app.example/admin/projects"));
    expect(out.headers.get("x-middleware-next")).toBe("1");
  });

  it("without a session the login redirect still wins, and the gate is off by default", async () => {
    session.mockResolvedValue(null);
    const out = await proxy(new NextRequest("https://app.example/projects"));
    expect(new URL(out.headers.get("location")!).pathname).toBe("/login");
    vi.stubEnv("WORKSPACE_SELECTION", "");
    session.mockResolvedValue({ roles: ["sbam-fde"] });
    const off = await proxy(new NextRequest("https://app.example/projects"));
    expect(off.headers.get("x-middleware-next")).toBe("1");
  });
});
