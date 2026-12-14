import { describe, expect, it } from "vitest";

import { clockSkewMs, expiryState, WARN_SECONDS } from "./session-expiry";

const NOW = Date.parse("2026-12-05T09:00:00Z");
const at = (seconds: number) => new Date(NOW + seconds * 1000).toISOString();

describe("session expiry presentation (server time only)", () => {
  it("a session the server does not manage shows nothing", () => {
    expect(expiryState(null, NOW).kind).toBe("unmanaged");
    expect(
      expiryState({ enforced: false, expires_at: null, idle_expires_at: null }, NOW).kind,
    ).toBe("unmanaged");
    expect(expiryState({ enforced: true, expires_at: null, idle_expires_at: null }, NOW).kind).toBe(
      "unmanaged",
    );
  });

  it("uses the earlier of the idle and absolute horizons", () => {
    const state = expiryState(
      { enforced: true, expires_at: at(3600), idle_expires_at: at(300) },
      NOW,
    );
    expect(state).toEqual({ kind: "ok", secondsLeft: 300 });
  });

  it("warns inside the warning window and expires at or after the horizon", () => {
    const info = (s: number) => ({ enforced: true, expires_at: at(s), idle_expires_at: at(s) });
    expect(expiryState(info(WARN_SECONDS), NOW).kind).toBe("warn");
    expect(expiryState(info(WARN_SECONDS + 1), NOW).kind).toBe("ok");
    expect(expiryState(info(0), NOW).kind).toBe("expired");
    expect(expiryState(info(-5), NOW).kind).toBe("expired");
  });

  it("ignores malformed horizons instead of trusting them", () => {
    expect(
      expiryState({ enforced: true, expires_at: "nonsense", idle_expires_at: at(120) }, NOW),
    ).toEqual({ kind: "ok", secondsLeft: 120 });
    expect(expiryState({ enforced: true, expires_at: "x", idle_expires_at: "y" }, NOW).kind).toBe(
      "unmanaged",
    );
  });

  it("corrects for browser clock skew from the server Date header", () => {
    expect(clockSkewMs("Sat, 05 Dec 2026 09:00:10 GMT", NOW)).toBe(10_000);
    expect(clockSkewMs(null, NOW)).toBe(0);
    expect(clockSkewMs("garbage", NOW)).toBe(0);
  });
});
