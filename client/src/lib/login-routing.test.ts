import { describe, expect, it } from "vitest";

import { continueTarget, legacyLoginTarget, loginUrl, workspaceHint } from "./login-routing";

describe("neutral customer login routing (M8)", () => {
  it("the default login is plain /login", () => {
    expect(loginUrl()).toBe("/login");
    expect(loginUrl({ workspace: "fde" })).toBe("/login");
  });

  it("keeps a safe return URL inside the hinted workspace and drops everything else", () => {
    expect(loginUrl({ workspace: "admin", callbackUrl: "/admin/projects?x=1" })).toBe(
      "/login?workspace=admin&callbackUrl=%2Fadmin%2Fprojects%3Fx%3D1",
    );
    for (const hostile of [
      "https://evil.example/admin",
      "//evil.example/admin",
      "/\\evil",
      "/admin/../projects",
      "/projects/x\nSet-Cookie: a=b",
      "/projects", // the other workspace's path
    ]) {
      expect(loginUrl({ workspace: "admin", callbackUrl: hostile }), hostile).toBe(
        "/login?workspace=admin",
      );
    }
  });

  it("workspace hint accepts only the two known workspaces", () => {
    expect(workspaceHint("admin")).toBe("admin");
    expect(workspaceHint(["admin", "fde"])).toBe("admin");
    for (const bad of [undefined, null, "", "super-admin", "ADMIN", "fde,admin", "../x"]) {
      expect(workspaceHint(bad as never)).toBe("fde");
    }
  });

  it("legacy login routes map to /login preserving error, callback and the masters landing", () => {
    expect(legacyLoginTarget("fde", {})).toBe("/login");
    expect(legacyLoginTarget("fde", { error: "NoRole" })).toBe("/login?error=NoRole");
    expect(legacyLoginTarget("admin", { callbackUrl: "/admin/rules" })).toBe(
      "/login?workspace=admin&callbackUrl=%2Fadmin%2Frules",
    );
    expect(legacyLoginTarget("admin-masters", {})).toBe(
      "/login?workspace=admin&callbackUrl=%2Fadmin%2Fmasters",
    );
  });

  it("an account is continued into the workspace its roles allow", () => {
    expect(continueTarget("fde")).toBe("/projects");
    expect(continueTarget("admin")).toBe("/admin/projects");
  });
});
