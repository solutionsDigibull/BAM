import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const ended = vi.hoisted(() => vi.fn());
vi.mock("@/lib/session-ended", () => ({ endSession: ended }));
vi.mock("@/lib/auth-browser-policy", () => ({ isProtectedPage: () => true }));

import { SessionExpiryWarning } from "./session-expiry-warning";

const NOW = Date.parse("2026-12-05T09:00:00Z");
const iso = (s: number) => new Date(NOW + s * 1000).toISOString();
const reply = (idleIn: number, status = 200) =>
  new Response(
    JSON.stringify({ enforced: true, expires_at: iso(3600), idle_expires_at: iso(idleIn) }),
    {
      status,
      headers: { date: new Date(NOW).toUTCString() },
    },
  );

describe("session expiry warning", () => {
  beforeEach(() => {
    vi.useFakeTimers({ now: NOW });
    ended.mockReset();
  });
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("shows nothing while the session is comfortably alive and polls with GET only", async () => {
    const fetcher = vi.fn().mockResolvedValue(reply(600));
    vi.stubGlobal("fetch", fetcher);
    render(<SessionExpiryWarning />);
    await act(async () => {});
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(fetcher.mock.calls.every(([, init]) => init?.method === "GET")).toBe(true);
  });

  it("does not poll or sign anyone out when the session is not server-managed (dev cookie)", async () => {
    // A dev-cookie session has no token and no endpoint: reading the 401 as "ended" signed it out.
    const fetcher = vi.fn().mockResolvedValue(new Response("{}", { status: 401 }));
    vi.stubGlobal("fetch", fetcher);
    render(<SessionExpiryWarning enabled={false} />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10 * 60 * 1000);
    });
    expect(fetcher).not.toHaveBeenCalled();
    expect(ended).not.toHaveBeenCalled();
  });

  it("warns inside the window, and only the explicit Continue posts", async () => {
    const fetcher = vi.fn().mockResolvedValueOnce(reply(30)).mockResolvedValue(reply(600));
    vi.stubGlobal("fetch", fetcher);
    render(<SessionExpiryWarning />);
    await act(async () => {});
    expect(screen.getByRole("alertdialog").textContent).toMatch(/30 seconds/);
    expect(fetcher.mock.calls.filter(([, init]) => init?.method === "POST")).toHaveLength(0);
    await act(async () => screen.getByRole("button", { name: /continue/i }).click());
    const post = fetcher.mock.calls.find(([, init]) => init?.method === "POST");
    expect(String(post?.[0])).toMatch(/auth\/session\/continue$/);
    expect(screen.queryByRole("alertdialog")).toBeNull();
  });

  it("leaves for sign-in when the server says 401 or the horizon passes", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply(10, 401)));
    render(<SessionExpiryWarning />);
    await act(async () => {});
    expect(ended).toHaveBeenCalled();
    cleanup();
    ended.mockReset();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(reply(3)));
    render(<SessionExpiryWarning />);
    await act(async () => {});
    await act(async () => void vi.advanceTimersByTime(4000));
    expect(ended).toHaveBeenCalled();
  });
});
