import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const session = vi.fn();
vi.mock("@/auth", () => ({
  auth: (handler: (req: unknown) => unknown) => async (req: { auth?: unknown }) => {
    req.auth = await session();
    return handler(req);
  },
}));

const { GET, POST, DELETE } = await import("./route");

const upstream = vi.fn<typeof fetch>();
const ORIGIN = "http://localhost:3000";
const T = "0f8fad5b-d9cb-469f-a165-70867728950e";
const json = (body: unknown, status = 200, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", ...headers },
  });

function call(
  handler: typeof GET,
  init: { method?: string; headers?: Record<string, string>; body?: string } = {},
) {
  return handler(new NextRequest(`${ORIGIN}/api/workspace`, init));
}
const write = (body: unknown) => ({
  method: "POST",
  headers: { origin: ORIGIN, host: "localhost:3000", "content-type": "application/json" },
  body: JSON.stringify(body),
});

describe("workspace BFF", () => {
  beforeEach(() => {
    vi.stubEnv("AUTH_SECRET", "s");
    vi.stubEnv("KEYCLOAK_ISSUER", "http://kc.test/realms/bullm");
    vi.stubEnv("SBAM_API_URL", "http://sbam-api:8000");
    vi.stubGlobal("fetch", upstream);
    session.mockResolvedValue({ accessToken: "session-token", portal: "admin" });
    upstream.mockReset();
  });
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  it("ws10 select stores the API context in an httpOnly cookie and never returns it", async () => {
    upstream.mockResolvedValue(
      json({
        context: "signed.ctx",
        expires_in: 600,
        tenant_id: T,
        name: "Alpha",
        roles: ["sbam-admin"],
      }),
    );
    const res = await call(POST, write({ tenant_id: T }));
    expect(res.status).toBe(200);
    const cookie = res.headers.get("set-cookie") ?? "";
    expect(cookie).toContain("bam-ws=signed.ctx");
    expect(cookie).toMatch(/HttpOnly/);
    expect(cookie).toMatch(/SameSite=Lax/);
    expect(cookie).toContain("Max-Age=600");
    expect(await res.text()).not.toContain("signed.ctx");
    expect(new Headers(upstream.mock.calls[0]![1]?.headers).get("authorization")).toBe(
      "Bearer session-token",
    );
  });

  it("ws11 uses the __Host- cookie over https", async () => {
    vi.stubEnv("AUTH_URL", "https://app.example.test");
    upstream.mockResolvedValue(
      json({ context: "c.d", expires_in: 60, tenant_id: T, name: "A", roles: ["sbam-admin"] }),
    );
    const res = await call(POST, {
      ...write({ tenant_id: T }),
      headers: { origin: "https://app.example.test", host: "app.example.test" },
    });
    const cookie = res.headers.get("set-cookie") ?? "";
    expect(cookie).toContain("__Host-bam-ws=c.d");
    expect(cookie).toContain("Secure");
  });

  it("ws12 refuses a cross-origin or malformed select before calling the API", async () => {
    const cross = await call(POST, {
      ...write({ tenant_id: T }),
      headers: { origin: "http://evil.test", host: "localhost:3000" },
    });
    expect(cross.status).toBe(403);
    expect((await call(POST, write({ tenant_id: "not-a-uuid" }))).status).toBe(400);
    expect((await call(POST, write({}))).status).toBe(400);
    expect(upstream).not.toHaveBeenCalled();
  });

  it("ws13 passes the API's step-up challenge through and sets no cookie", async () => {
    upstream.mockResolvedValue(
      json({ title: "x" }, 401, {
        "www-authenticate": 'Bearer error="insufficient_user_authentication", max_age="900"',
      }),
    );
    const res = await call(POST, write({ tenant_id: T }));
    expect(res.status).toBe(401);
    expect(res.headers.get("www-authenticate")).toContain("max_age");
    expect(res.headers.get("set-cookie")).toBeNull();
  });

  it("ws14 without a session there is no API call", async () => {
    session.mockResolvedValue(null);
    expect((await call(GET)).status).toBe(401);
    expect((await call(POST, write({ tenant_id: T }))).status).toBe(401);
    expect(upstream).not.toHaveBeenCalled();
  });

  it("ws15 the list marks the current selection only if it is still eligible and unexpired", async () => {
    const list = {
      decision: "pick",
      workspaces: [{ tenant_id: T, name: "Alpha", roles: ["sbam-fde"] }],
    };
    upstream.mockImplementation(async () => json(list));
    const hint = (tid: string, exp: number) =>
      `${btoa(JSON.stringify({ tid, exp })).replace(/=+$/, "")}.sig`;
    const future = Math.floor(Date.now() / 1000) + 300;
    const ok = await (await call(GET, { headers: { cookie: `bam-ws=${hint(T, future)}` } })).json();
    expect(ok.current).toBe(T);
    expect(ok.portal).toBe("admin");
    const old = await (await call(GET, { headers: { cookie: `bam-ws=${hint(T, 1)}` } })).json();
    expect(old.current).toBeNull();
    const other = await (
      await call(GET, {
        headers: { cookie: `bam-ws=${hint("11111111-1111-4111-8111-111111111111", future)}` },
      })
    ).json();
    expect(other.current).toBeNull();
  });

  it("ws16 leaving clears the cookie without needing the API", async () => {
    const res = await call(DELETE, {
      method: "DELETE",
      headers: { origin: ORIGIN, host: "localhost:3000" },
    });
    expect(res.headers.get("set-cookie")).toContain("Max-Age=0");
    expect(upstream).not.toHaveBeenCalled();
  });

  it.each([
    ["admin", "sbam-fde", "fde"],
    ["fde", "sbam-admin", "admin"],
  ])(
    "requires a new client before setting a context for %s -> %s",
    async (portal, role, required) => {
      session.mockResolvedValue({ accessToken: "session-token", portal });
      upstream.mockResolvedValue(
        json({
          context: "never-store",
          expires_in: 600,
          tenant_id: T,
          name: "Alpha",
          roles: [role],
        }),
      );
      const res = await call(POST, write({ tenant_id: T }));
      expect(res.status).toBe(409);
      expect(res.headers.get("set-cookie")).toBeNull();
      expect(await res.json()).toEqual({
        code: "PORTAL_SWITCH_REQUIRED",
        portal: required,
        tenant_id: T,
      });
    },
  );

  it("a session without an issuing portal cannot call workspace APIs", async () => {
    session.mockResolvedValue({ accessToken: "session-token" });
    expect((await call(GET)).status).toBe(401);
    expect(upstream).not.toHaveBeenCalled();
  });

  it("does not create a picker/root redirect loop when selection is enabled but unavailable", async () => {
    vi.stubEnv("WORKSPACE_SELECTION", "on");
    upstream.mockResolvedValue(json({}, 404));
    expect((await call(GET)).status).toBe(503);
  });
});
