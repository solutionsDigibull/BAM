import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { upstreamPath } from "@/lib/proxy-path";

// Auth.js `auth(handler)` runs the jwt callback (refresh) and puts the session on `req.auth`.
const session = vi.fn();
vi.mock("@/auth", () => ({
  auth:
    (handler: (req: unknown, ctx: unknown) => unknown) =>
    async (req: { auth?: unknown }, ctx: unknown) => {
      req.auth = await session();
      return handler(req, ctx);
    },
}));

// The central session admit (src/lib/admit.ts has its own tests): "ok" unless a test says the session was revoked.
const admitResult = vi.fn<() => Promise<string>>();
vi.mock("@/lib/admit", () => ({ admit: () => admitResult() }));

const { GET, POST } = await import("./route");

const upstream = vi.fn<typeof fetch>();
const ORIGIN = "http://localhost:3000";

function call(
  handler: typeof GET,
  path: string,
  init: { method?: string; headers?: Record<string, string>; body?: string } = {},
) {
  const req = new NextRequest(`${ORIGIN}/api/proxy/${path}`, init);
  return handler(req, { params: Promise.resolve({ path: path.split("?")[0]!.split("/") }) });
}

describe("API proxy (E1.14)", () => {
  beforeEach(() => {
    vi.stubEnv("AUTH_SECRET", "test-secret");
    vi.stubEnv("KEYCLOAK_ISSUER", "http://kc.test/realms/bullm");
    vi.stubEnv("SBAM_API_URL", "http://sbam-api:8000");
    vi.stubGlobal("fetch", upstream);
    session.mockResolvedValue({ accessToken: "session-token" });
    admitResult.mockReset();
    admitResult.mockResolvedValue("ok");
    upstream.mockReset();
    upstream.mockResolvedValue(
      new Response('{"ok":true}', { headers: { "content-type": "application/json", etag: '"5"' } }),
    );
  });
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  it("e1_14_t01 forwards the session token upstream and never returns it", async () => {
    const res = await call(GET, "api/v1/me");
    const [url, init] = upstream.mock.calls[0]!;
    expect(String(url)).toMatch(/\/api\/v1\/me$/);
    expect(new Headers(init?.headers).get("authorization")).toBe("Bearer session-token");
    expect(res.status).toBe(200);
    expect(res.headers.get("etag")).toBe('"5"');
    expect([...res.headers.keys()]).not.toContain("authorization");
    expect(await res.text()).not.toContain("session-token");
  });

  it("preserves the RFC 9470 challenge so an approval can request fresh admin authentication", async () => {
    const challenge =
      'Bearer error="insufficient_user_authentication", acr_values="2", max_age="300"';
    upstream.mockResolvedValue(
      new Response("{}", {
        status: 401,
        headers: { "content-type": "application/problem+json", "www-authenticate": challenge },
      }),
    );
    const res = await call(GET, "api/v1/admin/account-approvals");
    expect(res.status).toBe(401);
    expect(res.headers.get("www-authenticate")).toBe(challenge);
    expect(res.headers.get("authorization")).toBeNull();
  });

  it("m2 a REVOKED session is 401 on every route, /workspaces included, and nothing reaches the API", async () => {
    admitResult.mockResolvedValue("revoked");
    for (const path of ["api/v1/workspaces", "api/v1/me", "api/v1/projects"]) {
      const res = await call(GET, path);
      expect(res.status).toBe(401);
      expect(await res.text()).not.toContain("tenant");
    }
    expect(upstream).not.toHaveBeenCalled();
  });

  it("m2 an unreachable authority is not a revoke for data routes: the request goes on (the API re-admits it)", async () => {
    admitResult.mockResolvedValue("unavailable");
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    expect((await call(GET, "api/v1/projects")).status).toBe(200);
    expect(upstream).toHaveBeenCalledTimes(1);
    expect(warn).toHaveBeenCalledWith(expect.stringContaining("proxy_admit_unavailable"));
    warn.mockRestore();
  });

  it("m2 the account routes (/workspaces) FAIL CLOSED when the authority is unreachable: the API does not re-admit them", async () => {
    admitResult.mockResolvedValue("unavailable");
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    for (const path of ["api/v1/workspaces", "api/v1/workspaces/select"]) {
      expect((await call(path.endsWith("select") ? POST : GET, path)).status).toBe(503);
    }
    expect(upstream).not.toHaveBeenCalled();
    warn.mockRestore();
  });

  it("ws01 forwards the workspace context ONLY from the httpOnly cookie, never from a header", async () => {
    await call(GET, "api/v1/me", {
      headers: {
        cookie: "bam-ws=signed.context",
        "x-bam-workspace": "forged.value",
        "x-bam-workspace-id": "0f8fad5b-d9cb-469f-a165-70867728950e",
      },
    });
    const sent = new Headers(upstream.mock.calls[0]![1]?.headers);
    expect(sent.get("x-bam-workspace")).toBe("signed.context"); // the cookie wins; the forged header is gone
    expect(sent.get("x-bam-workspace-id")).toBe("0f8fad5b-d9cb-469f-a165-70867728950e");
    expect(sent.get("cookie")).toBeNull();
  });

  it("ws02 sends no workspace context when there is no cookie, even if a header is supplied", async () => {
    await call(GET, "api/v1/me", { headers: { "x-bam-workspace": "forged.value" } });
    expect(new Headers(upstream.mock.calls[0]![1]?.headers).get("x-bam-workspace")).toBeNull();
  });

  it("dig5 tells the API which site the browser used, so uploads go to that site", async () => {
    await call(GET, "api/v1/me", {
      headers: { "x-forwarded-host": "bam-test.example", "x-forwarded-proto": "https" },
    });
    const sent = new Headers(upstream.mock.calls[0]![1]?.headers);
    expect(sent.get("x-forwarded-host")).toBe("bam-test.example");
    expect(sent.get("x-forwarded-proto")).toBe("https");

    upstream.mockClear();
    // no edge proxy in front: the Host the browser sent, and the request's own scheme
    await call(GET, "api/v1/me", { headers: { host: "localhost:3000" } });
    const direct = new Headers(upstream.mock.calls[0]![1]?.headers);
    expect(direct.get("x-forwarded-host")).toBe("localhost:3000");
    expect(direct.get("x-forwarded-proto")).toBe("http");
  });

  it("staging_mcp_t01 carries the MCP session id both ways (the workflow UI's session)", async () => {
    upstream.mockResolvedValue(
      new Response("{}", {
        headers: { "content-type": "application/json", "mcp-session-id": "sess-1" },
      }),
    );
    const res = await call(
      POST,
      "api/v1/projects/0190f3a2-7b1c-7d4e-8f00-000000000001/workflows/0190f3a2-7b1c-7d4e-8f00-0000000000c1/staging/mcp",
      {
        method: "POST",
        headers: {
          "content-type": "application/json",
          "mcp-session-id": "sess-0",
          cookie: "a=b",
          origin: ORIGIN,
          host: "localhost:3000",
        },
        body: "{}",
      },
    );
    const [, init] = upstream.mock.calls[0]!;
    const sent = new Headers(init?.headers);
    expect(sent.get("mcp-session-id")).toBe("sess-0");
    expect(sent.get("cookie")).toBeNull(); // the allow-list still holds for everything else
    expect(res.headers.get("mcp-session-id")).toBe("sess-1");
  });

  it("passes a download's file name and no-store through (masters export, E3.4)", async () => {
    upstream.mockResolvedValue(
      new Response("xlsx", {
        headers: {
          "content-type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
          "content-disposition": 'attachment; filename="BAM_masters_Tenant-A_20261022.xlsx"',
          "cache-control": "no-store",
          "set-cookie": "upstream=1",
        },
      }),
    );
    const res = await call(GET, "api/v1/admin/masters/export");
    expect(res.headers.get("content-disposition")).toContain("BAM_masters_Tenant-A_20261022.xlsx");
    expect(res.headers.get("cache-control")).toBe("private, no-store, max-age=0, must-revalidate");
    expect(res.headers.get("set-cookie")).toBeNull(); // still an allowlist
  });

  it.each([
    ["http:", "169.254.169.254"],
    ["api", "v1", "..", "..", "admin"],
    ["api", "v1", "x%2F..%2Fadmin"],
    ["api", "v1", "a/../../b"],
    ["admin", "users"],
    ["api", "v1"],
  ])("e1_14_t03 SSRF path %j is a 400 and makes no upstream call", (...segments) => {
    expect(upstreamPath(segments)).toBeNull();
  });

  it("e6_5 a SOW citation id with # is forwarded as %23, not read as a fragment", () => {
    expect(
      upstreamPath(["api", "v1", "projects", "p1", "sow", "versions", "1", "citations", "0a1b#c2"]),
    ).toBe("/api/v1/projects/p1/sow/versions/1/citations/0a1b%23c2");
    expect(upstreamPath(["api", "v1", "x?y"])).toBeNull();
  });

  it("e1_14_t03 absolute URL through the route is a 400 with no outbound request", async () => {
    const res = await call(GET, "http://169.254.169.254/latest");
    expect(res.status).toBe(400);
    expect(res.headers.get("content-type")).toBe("application/problem+json");
    expect(upstream).not.toHaveBeenCalled();
  });

  it("e1_14_t07 anonymous call is a 401 with no upstream call", async () => {
    session.mockResolvedValue(null);
    const res = await call(GET, "api/v1/projects");
    expect(res.status).toBe(401);
    expect(upstream).not.toHaveBeenCalled();
  });

  it("e2_5 a session whose refresh failed is a 401 with no upstream call", async () => {
    session.mockResolvedValue({ error: "RefreshFailed", accessToken: undefined });
    const res = await call(GET, "api/v1/projects");
    expect(res.status).toBe(401);
    expect(upstream).not.toHaveBeenCalled();
  });

  it("e1_14_t08 a browser Authorization header is replaced by the session token", async () => {
    await call(GET, "api/v1/projects", {
      headers: {
        authorization: "Bearer forged",
        cookie: "authjs.session-token=x",
        "if-match": '"5"',
      },
    });
    const headers = new Headers(upstream.mock.calls[0]![1]?.headers);
    expect(headers.get("authorization")).toBe("Bearer session-token");
    expect(headers.get("cookie")).toBeNull();
    expect(headers.get("if-match")).toBe('"5"');
  });

  it("refuses a cross-origin write (CSRF) and forwards a same-origin one", async () => {
    const evil = await call(POST, "api/v1/projects", {
      method: "POST",
      headers: { origin: "https://evil.test" },
      body: "{}",
    });
    expect(evil.status).toBe(403);
    expect(upstream).not.toHaveBeenCalled();

    await call(POST, "api/v1/projects", {
      method: "POST",
      headers: {
        origin: ORIGIN,
        host: "localhost:3000",
        "idempotency-key": "k1",
        "content-type": "application/json",
      },
      body: '{"name":"a"}',
    });
    const init = upstream.mock.calls[0]![1];
    expect(init?.method).toBe("POST");
    expect(new Headers(init?.headers).get("idempotency-key")).toBe("k1");
  });

  it("accepts a same-origin write when the server's own URL is the container bind address", async () => {
    const req = new NextRequest("http://0.0.0.0:3000/api/proxy/api/v1/projects", {
      method: "POST",
      headers: { origin: ORIGIN, host: "localhost:3000" },
      body: "{}",
    });
    const res = await POST(req, { params: Promise.resolve({ path: ["api", "v1", "projects"] }) });
    expect(res.status).toBe(200);
    expect(upstream).toHaveBeenCalledOnce();
  });

  it("refuses a write with no or a null Origin", async () => {
    for (const origin of [undefined, "null"]) {
      const res = await call(POST, "api/v1/projects", {
        method: "POST",
        headers: origin ? { origin } : {},
        body: "{}",
      });
      expect(res.status).toBe(403);
    }
    expect(upstream).not.toHaveBeenCalled();
  });

  it.each([
    ["GET", "api/v1/admin/smtp/status"],
    ["POST", "api/v1/admin/filetypes/import"],
    ["GET", "api/v1/Admin/SMTP/Status"],
  ])(
    "adr0049_t01 %s /%s is never forwarded: 404 with no outbound request",
    async (method, path) => {
      const handler = method === "POST" ? POST : GET;
      const res = await call(handler, path, {
        method,
        headers: { origin: ORIGIN, host: "localhost:3000" },
      });
      expect(res.status).toBe(404);
      expect(upstream).not.toHaveBeenCalled();
    },
  );

  it("adr0049_t02 routes next to the super-admin ones still forward", async () => {
    for (const path of ["api/v1/admin/filetypes", "api/v1/admin/account-approvals"]) {
      upstream.mockClear();
      const res = await call(GET, path);
      expect(res.status).toBe(200);
      expect(upstream).toHaveBeenCalledTimes(1);
    }
  });

  it("turns a non-JSON upstream 5xx into problem+json 502", async () => {
    upstream.mockResolvedValue(
      new Response("<html>bad gateway</html>", {
        status: 502,
        headers: { "content-type": "text/html" },
      }),
    );
    const res = await call(GET, "api/v1/projects");
    expect(res.status).toBe(502);
    expect(res.headers.get("content-type")).toBe("application/problem+json");
    expect(await res.text()).not.toContain("<html>");
  });
});

it("configured public origin rejects downgrade even at the same host", async () => {
  vi.stubEnv("AUTH_SECRET", "test-secret");
  vi.stubEnv("KEYCLOAK_ISSUER", "https://idp.example");
  vi.stubEnv("AUTH_URL", "https://app.example");
  session.mockResolvedValue({ accessToken: "synthetic" });
  upstream.mockClear();
  const res = await POST(
    new NextRequest("https://app.example/api/proxy/api/v1/projects", {
      method: "POST",
      headers: { origin: "http://app.example", host: "app.example" },
      body: "{}",
    }),
    { params: Promise.resolve({ path: ["api", "v1", "projects"] }) },
  );
  expect(res.status).toBe(403);
  expect(upstream).not.toHaveBeenCalled();
  expect(res.headers.get("cache-control")).toContain("no-store");
  vi.unstubAllEnvs();
});
