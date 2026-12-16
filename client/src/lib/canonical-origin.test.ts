import { describe, expect, it } from "vitest";

import { canonicalRedirect } from "./canonical-origin";

describe("canonical origin", () => {
  it("sends a loopback alias to the configured origin, keeping path and query", () => {
    expect(
      canonicalRedirect("http://localhost:3100", "http://127.0.0.1:3100/login?x=1", "GET"),
    ).toBe("http://localhost:3100/login?x=1");
  });
  it("leaves the canonical host, other hosts and unsafe methods alone", () => {
    expect(
      canonicalRedirect("http://localhost:3100", "http://localhost:3100/login", "GET"),
    ).toBeNull();
    expect(
      canonicalRedirect("https://portal.example.com", "https://evil.test/login", "GET"),
    ).toBeNull();
    expect(canonicalRedirect("http://localhost:3100", "http://evil.test/login", "GET")).toBeNull();
    expect(
      canonicalRedirect("http://localhost:3100", "http://127.0.0.1:3100/login", "POST"),
    ).toBeNull();
    expect(canonicalRedirect(undefined, "http://127.0.0.1:3100/login", "GET")).toBeNull();
  });
});
