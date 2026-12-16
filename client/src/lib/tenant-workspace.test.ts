import { describe, expect, it, vi } from "vitest";

import {
  clearTenantScopedBrowserState,
  liveContextTenant,
  contextHint,
  cookieName,
  isTenantId,
  workspaceLanding,
  workspacePortal,
} from "./tenant-workspace";

const T = "0f8fad5b-d9cb-469f-a165-70867728950e";
const b64 = (o: unknown) =>
  btoa(JSON.stringify(o)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");

describe("tenant workspace helpers", () => {
  it("names the cookie with the __Host- prefix only over https", () => {
    expect(cookieName(true)).toBe("__Host-bam-ws");
    expect(cookieName(false)).toBe("bam-ws");
  });

  it("reads only the tenant and expiry hint from a well-formed context", () => {
    expect(contextHint(`${b64({ tid: T.toUpperCase(), exp: 99 })}.sig`)).toEqual({
      tenantId: T,
      expires: 99,
    });
  });

  it.each([
    undefined,
    "",
    "nodot",
    "a.b.c",
    `${b64({ tid: "nope", exp: 1 })}.s`,
    `${b64({ tid: T })}.s`,
    `${b64([1])}.s`,
    "%%%.s",
    `${"a".repeat(800)}.s`,
  ])("treats %j as no selection", (cookie) => {
    expect(contextHint(cookie as string | undefined)).toBeNull();
  });

  it("names the tenant only for an unexpired context", () => {
    const cookie = `${b64({ tid: T, exp: 1000 })}.sig`;
    expect(liveContextTenant(cookie, 999_000)).toBe(T);
    expect(liveContextTenant(cookie, 1_000_000)).toBeNull();
    expect(liveContextTenant(undefined)).toBeNull();
  });

  it("validates tenant ids", () => {
    expect(isTenantId(T)).toBe(true);
    expect(isTenantId("x")).toBe(false);
    expect(isTenantId(5)).toBe(false);
  });

  it("lands admins in the admin portal and everyone else in projects", () => {
    expect(workspaceLanding(["sbam-admin"])).toBe("/admin/projects");
    expect(workspaceLanding(["sbam-fde"])).toBe("/projects");
    expect(workspaceLanding(["sbam-fde", "sbam-admin"])).toBe("/admin/projects");
  });

  it("retains the issuing client when both roles are usable, and identifies a required crossing", () => {
    const both = ["sbam-admin", "sbam-fde"];
    expect(workspaceLanding(both, "fde")).toBe("/projects");
    expect(workspaceLanding(both, "admin")).toBe("/admin/projects");
    expect(workspacePortal(["sbam-fde"], "admin")).toBe("fde");
    expect(workspacePortal(["sbam-admin"], "fde")).toBe("admin");
  });

  it("clears tenant-derived browser state, tolerating blocked storage", () => {
    const removeItem = vi.fn();
    clearTenantScopedBrowserState({ removeItem });
    expect(removeItem).toHaveBeenCalledWith("sbam-admin-search-history-v1");
    expect(() =>
      clearTenantScopedBrowserState({
        removeItem: () => {
          throw new Error("blocked");
        },
      }),
    ).not.toThrow();
    expect(() => clearTenantScopedBrowserState(undefined)).not.toThrow();
  });
});
