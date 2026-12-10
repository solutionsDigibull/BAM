import { describe, expect, it } from "vitest";

import { assertSecureWhenDeployed, secureCookies } from "./cookie-policy";

describe("auth cookie policy", () => {
  it("is Secure for https and not for local http", () => {
    expect(secureCookies("https://app.example")).toBe(true);
    expect(secureCookies("http://localhost:3000")).toBe(false);
    expect(secureCookies(undefined)).toBe(false);
  });
  it("a deployed profile without https refuses to start; with https it is fine", () => {
    expect(() => assertSecureWhenDeployed({ SBAM_DEPLOYED: "1", AUTH_URL: "http://x" })).toThrow();
    expect(() => assertSecureWhenDeployed({ SBAM_DEPLOYED: "1" })).toThrow();
    expect(() =>
      assertSecureWhenDeployed({ SBAM_DEPLOYED: "1", AUTH_URL: "https://app.example" }),
    ).not.toThrow();
    expect(() => assertSecureWhenDeployed({ AUTH_URL: "http://localhost" })).not.toThrow();
  });
});
