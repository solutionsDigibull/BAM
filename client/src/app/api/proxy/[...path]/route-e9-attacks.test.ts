import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// #1268 chaos / red-team: try to reach a super-admin route (ADR 0049 d) through the browser proxy.
// Segments are what Next hands the handler AFTER it URL-decodes the path, so a decoded `%2e%2e` is `..`.
const session = vi.fn();
vi.mock("@/auth", () => ({
  auth:
    (handler: (req: unknown, ctx: unknown) => unknown) =>
    async (req: { auth?: unknown }, ctx: unknown) => {
      req.auth = await session();
      return handler(req, ctx);
    },
}));

const { GET, POST, PATCH, PUT, DELETE } = await import("./route");

const upstream = vi.fn<typeof fetch>();
const ORIGIN = "http://localhost:3000";
const HANDLERS = { GET, POST, PATCH, PUT, DELETE };
type Method = keyof typeof HANDLERS;

function call(method: Method, segments: string[], headers: Record<string, string> = {}) {
  const url = `${ORIGIN}/api/proxy/${segments.map(encodeURIComponent).join("/")}`;
  const req = new NextRequest(url, {
    method,
    headers: { origin: ORIGIN, host: "localhost:3000", ...headers },
  });
  return HANDLERS[method](req, { params: Promise.resolve({ path: segments }) });
}

const SUPER = [
  ["admin", "tenants"],
  ["admin", "tenants", "0190b5f2-aaaa-7bbb-8ccc-0123456789ab"],
  ["admin", "filetypes", "import"],
];

// Each variant must either be refused (404 deny, 400 bad path) or, if forwarded, must not land on a
// super-admin route upstream (the API routes are exact and case-sensitive).
const VARIANTS: [string, (s: string[]) => string[]][] = [
  ["as listed", (s) => s],
  ["upper case", (s) => s.map((x) => x.toUpperCase())],
  ["mixed case", (s) => s.map((x, i) => (i % 2 ? x.toUpperCase() : x))],
  ["trailing empty segment", (s) => [...s, ""]],
  ["leading empty segment", (s) => ["", ...s]],
  ["double slash (empty middle)", (s) => [s[0]!, "", ...s.slice(1)]],
  ["decoded %2e dot segment", (s) => [s[0]!, ".", ...s.slice(1)]],
  ["decoded %2e%2e up-and-over", (s) => ["x", "..", ...s]],
  ["%2f inside a segment", (s) => [s.join("/"), ...[]]],
  ["semicolon parameter", (s) => s.map((x, i) => (i === s.length - 1 ? `${x};a=b` : x))],
  ["trailing dot", (s) => s.map((x, i) => (i === s.length - 1 ? `${x}.` : x))],
  ["percent-encoded letter", (s) => s.map((x, i) => (i === 0 ? x.replace("a", "%61") : x))],
  ["backslash", (s) => [s.join("\\")]],
  ["unicode fullwidth", (s) => s.map((x, i) => (i === 0 ? x.replace("a", "ａ") : x))],
  ["NUL byte", (s) => s.map((x, i) => (i === 0 ? `${x}\u0000` : x))],
  ["CRLF", (s) => s.map((x, i) => (i === 0 ? `${x}\r\nX: y` : x))],
];

describe("adr0049 e9: the browser proxy and the super-admin deny list", () => {
  beforeEach(() => {
    vi.stubEnv("AUTH_SECRET", "test-secret");
    vi.stubEnv("KEYCLOAK_ISSUER", "http://kc.test/realms/bullm");
    vi.stubEnv("SBAM_API_URL", "http://sbam-api:8000");
    vi.stubGlobal("fetch", upstream);
    session.mockResolvedValue({ accessToken: "session-token" });
    upstream.mockReset();
    upstream.mockResolvedValue(
      new Response("{}", { headers: { "content-type": "application/json" } }),
    );
  });
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  for (const method of Object.keys(HANDLERS) as Method[]) {
    for (const [name, mutate] of VARIANTS) {
      it(`e9_t43 ${method} super-admin route, ${name}: refused or never lands on a platform path`, async () => {
        for (const route of SUPER) {
          upstream.mockClear();
          const res = await call(method, ["api", "v1", ...mutate(route)]);
          if (upstream.mock.calls.length === 0) {
            expect([400, 404]).toContain(res.status);
            continue;
          }
          // Forwarded: the exact upstream path must not equal a platform route (case-sensitive match upstream).
          const url = new URL(String(upstream.mock.calls[0]![0]));
          const platform = [
            /^\/api\/v1\/admin\/tenants$/,
            /^\/api\/v1\/admin\/tenants\/[^/]+$/,
            /^\/api\/v1\/admin\/filetypes\/import$/,
          ];
          expect(
            platform.some((p) => p.test(url.pathname)),
            `${method} ${url.pathname}`,
          ).toBe(false);
        }
      });
    }
  }

  it("e9_t43 a method-override header on an allowed route is not forwarded upstream", async () => {
    await call("POST", ["api", "v1", "admin", "users"], {
      "x-http-method-override": "DELETE",
      "x-forwarded-for": "10.0.0.1",
      "x-original-url": "/api/v1/admin/tenants",
      "x-rewrite-url": "/api/v1/admin/tenants",
    });
    const sent = new Headers(upstream.mock.calls[0]![1]!.headers);
    for (const h of [
      "x-http-method-override",
      "x-original-url",
      "x-rewrite-url",
      "x-forwarded-for",
    ]) {
      expect(sent.has(h), h).toBe(false);
    }
  });

  it("e9_t43 the deny answer does not depend on the session (anonymous is the same 404)", async () => {
    session.mockResolvedValue(null);
    const res = await call("GET", ["api", "v1", "admin", "tenants"]);
    expect(res.status).toBe(404);
    expect(upstream).not.toHaveBeenCalled();
  });
});
