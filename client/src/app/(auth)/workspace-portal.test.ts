import { afterEach, expect, it, vi } from "vitest";

const { signIn, remove } = vi.hoisted(() => ({ signIn: vi.fn(), remove: vi.fn() }));
vi.mock("@/auth", () => ({ signIn, providerId: (portal: string) => `keycloak-${portal}` }));
vi.mock("next/headers", () => ({ cookies: async () => ({ delete: remove }) }));
vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("NOT_FOUND");
  },
  redirect: vi.fn(),
}));
vi.mock("@/lib/session", () => ({ keycloakEnabled: () => true }));
vi.mock("@/lib/end-session", () => ({ terminateSession: vi.fn() }));

import { enterWorkspacePortal } from "./actions";
const T = "0f8fad5b-d9cb-469f-a165-70867728950e";
const form = (portal: string, fields: Record<string, string> = {}) => {
  const data = new FormData();
  for (const [name, value] of Object.entries({ portal, tenant_id: T, ...fields }))
    data.set(name, value);
  return data;
};
afterEach(() => vi.clearAllMocks());

it.each(["admin", "fde"])(
  "workspace crossing uses the %s client and clears the prior context",
  async (portal) => {
    await enterWorkspacePortal(form(portal));
    expect(remove.mock.calls.map((call) => call[0])).toEqual(["__Host-bam-ws", "bam-ws"]);
    expect(signIn).toHaveBeenCalledWith(
      `keycloak-${portal}`,
      { redirectTo: `/workspace?tenant=${T}` },
      undefined,
    );
  },
);

it("fresh verification preserves only an in-portal return path and requests the required assurance", async () => {
  await enterWorkspacePortal(form("admin", { verify: "1", acr: "2", next: "/admin/users" }));
  expect(signIn).toHaveBeenCalledWith(
    "keycloak-admin",
    { redirectTo: `/workspace?tenant=${T}&next=%2Fadmin%2Fusers` },
    { prompt: "login", max_age: "0", acr_values: "2" },
  );
  signIn.mockClear();
  await enterWorkspacePortal(
    form("fde", { next: "https://other.example", verify: "1", acr: "injected" }),
  );
  expect(signIn).toHaveBeenCalledWith(
    "keycloak-fde",
    { redirectTo: `/workspace?tenant=${T}` },
    { prompt: "login", max_age: "0" },
  );
});

it("rejects malformed tenant selectors before touching cookies or initiating authentication", async () => {
  await expect(enterWorkspacePortal(form("admin", { tenant_id: "../../invalid" }))).rejects.toThrow(
    "NOT_FOUND",
  );
  expect(remove).not.toHaveBeenCalled();
  expect(signIn).not.toHaveBeenCalled();
});
