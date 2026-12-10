import { describe, expect, it } from "vitest";

import {
  isPrivateResponse,
  isProtectedPage,
  privateResponse,
  resourceDestination,
} from "./auth-browser-policy";

describe("browser authentication privacy", () => {
  it.each(["/", "/admin", "/admin/projects", "/projects", "/projects/one", "/registry/one"])(
    "guards %s",
    (path) => {
      expect(isProtectedPage(path)).toBe(true);
      expect(isPrivateResponse(path)).toBe(true);
    },
  );
  it.each([
    "/login-fde",
    "/login-admin",
    "/api/auth/session",
    "/api/auth/callback/keycloak-fde",
    "/api/proxy/api/v1/me",
  ])("protects auth metadata from caches at %s", (path) => {
    expect(isPrivateResponse(path)).toBe(true);
  });
  it.each([
    "/_next/static/app.js",
    "/administrator",
    "/projects-other",
    "/api/public",
    "/favicon.ico",
  ])("does not overmatch %s", (path) => {
    expect(isPrivateResponse(path)).toBe(false);
  });
  it("overrides even a public upstream cache policy without dropping cookies", () => {
    const response = new Response("private", {
      headers: { "cache-control": "public, max-age=3600", "set-cookie": "synthetic=1; HttpOnly" },
    });
    expect(privateResponse(response)).toBe(response);
    expect(response.headers.get("cache-control")).toBe(
      "private, no-store, max-age=0, must-revalidate",
    );
    expect(response.headers.get("referrer-policy")).toBe("no-referrer");
    expect(response.headers.get("set-cookie")).toContain("HttpOnly");
  });
});

it("does not carry OAuth artefacts into resource callback links", () => {
  expect(
    resourceDestination("/projects", "?tab=2&code=x&STATE=y&access_token=z&session_state=s"),
  ).toBe("/projects?tab=2");
});

it("keeps authentication hints out of explicit callback destinations", async () => {
  const { safeCallback } = await import("./landing");
  expect(safeCallback("/projects?code=synthetic&tab=files&id_token=synthetic", "fde")).toBe(
    "/projects?tab=files",
  );
});
