import { NextRequest } from "next/server";
import { afterEach, expect, test, vi } from "vitest";

const { signIn, remove, session } = vi.hoisted(() => ({
  signIn: vi.fn(async () => "https://idp.example/authorize"),
  remove: vi.fn(),
  session: {
    value: { portal: "admin", roles: ["sbam-admin"] } as {
      portal?: string;
      roles: string[];
    } | null,
  },
}));
vi.mock("@/auth", () => ({ signIn, providerId: (portal: string) => `keycloak-${portal}` }));
vi.mock("next/headers", () => ({ cookies: async () => ({ delete: remove }) }));
vi.mock("@/lib/session", () => ({ getSession: async () => session.value }));
import { GET } from "./route";

afterEach(() => {
  vi.clearAllMocks();
  session.value = { portal: "admin", roles: ["sbam-admin"] };
});
const request = (params: Record<string, string> = {}, site = "same-origin") =>
  new NextRequest(`https://app.example/api/session/verify?${new URLSearchParams(params)}`, {
    headers: { "sec-fetch-site": site },
  });

test.each(["admin", "fde"])(
  "fresh verification retains the trusted %s client and cleans context",
  async (portal) => {
    session.value = { portal, roles: [`sbam-${portal}`] };
    const response = await GET(
      request({
        next:
          portal === "admin"
            ? "/admin/projects?code=discard"
            : "/projects/id/workbench#/validation/versions",
        portal: portal === "admin" ? "fde" : "admin",
      }),
    );
    expect(signIn).toHaveBeenCalledWith(
      `keycloak-${portal}`,
      {
        redirect: false,
        redirectTo:
          portal === "admin" ? "/admin/projects" : "/projects/id/workbench#/validation/versions",
      },
      { acr_values: "2", max_age: "0", prompt: "login" },
    );
    expect(remove.mock.calls.map((call) => call[0])).toEqual(["__Host-bam-ws", "bam-ws"]);
    expect(response.headers.get("location")).toBe("https://idp.example/authorize");
    expect(response.headers.get("cache-control")).toContain("no-store");
  },
);

test.each(["https://evil.example/", "//evil.example/", "/projects/foreign"])(
  "rejects a foreign Admin destination: %s",
  async (next) => {
    await GET(request({ next }));
    expect(signIn).toHaveBeenCalledWith(
      "keycloak-admin",
      { redirect: false, redirectTo: "/admin/projects" },
      expect.anything(),
    );
  },
);

test("a supported acr-1 challenge still forces fresh authentication", async () => {
  await GET(request({ acr: "1" }));
  expect(signIn).toHaveBeenCalledWith("keycloak-admin", expect.anything(), {
    acr_values: "1",
    max_age: "0",
    prompt: "login",
  });
});

test("an absent or ambiguous issuing portal ends the session instead of guessing a client", async () => {
  session.value = { roles: ["sbam-admin", "sbam-fde"] };
  const response = await GET(request({ portal: "fde" }));
  expect(response.headers.get("location")).toBe("https://app.example/api/session/end");
  expect(signIn).not.toHaveBeenCalled();
});

test("cross-site requests never start verification", async () => {
  expect((await GET(request({}, "cross-site"))).status).toBe(403);
  expect(signIn).not.toHaveBeenCalled();
  expect(remove).not.toHaveBeenCalled();
});
