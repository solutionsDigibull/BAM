import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { endSession, guardPoll, resetSessionEnded, sessionHasEnded } from "./session-ended";

const assign = vi.fn();

const at = (pathname: string, search = "") =>
  vi.stubGlobal("location", { origin: "http://localhost:3000", pathname, search, replace: assign });

beforeEach(() => {
  resetSessionEnded();
  assign.mockClear();
  at("/projects/p1/documents", "?tab=2");
});
afterEach(() => {
  vi.unstubAllGlobals();
  document.documentElement.style.visibility = "";
});

const query = (error: unknown) => ({ state: { error } });

describe("polling after the session ended (#796)", () => {
  it("a polled query that failed with 401 stops polling and sends the user to login once", () => {
    const poll = guardPoll(() => 2000);
    expect(poll(query({ statusCode: 401 }))).toBe(false);
    expect(poll(query({ statusCode: 401 }))).toBe(false);
    expect(poll(query({ statusCode: 401 }))).toBe(false);
    expect(assign).toHaveBeenCalledTimes(1);
    // the SERVER ends the session first (cookie + authority + Keycloak SSO), then lands on login
    expect(assign).toHaveBeenCalledWith("/api/session/end");
    expect(sessionHasEnded()).toBe(true);
  });

  it("keeps the caller's interval while there is no 401", () => {
    const poll = guardPoll(() => 2000);
    expect(poll(query(null))).toBe(2000);
    expect(poll(query({ statusCode: 500 }))).toBe(2000);
    expect(poll(query({ statusCode: 403 }))).toBe(2000);
    expect(assign).not.toHaveBeenCalled();
  });

  it("passes the query to the caller's callback and keeps its `false`", () => {
    const poll = guardPoll((q: ReturnType<typeof query>) => (q.state.error ? 1 : false));
    expect(poll(query(null))).toBe(false);
  });

  it("the admin portal also ends the session server-side before login", () => {
    at("/admin/projects");
    window.localStorage.setItem("sbam-admin-search-history-v1", "fixture search");
    endSession();
    expect(window.localStorage.getItem("sbam-admin-search-history-v1")).toBeNull();
    expect(assign).toHaveBeenCalledWith("/api/session/end");
  });

  it("on a login page nothing happens, so there is no redirect loop", () => {
    at("/login");
    expect(guardPoll(() => 1)(query({ statusCode: 401 }))).toBe(false);
    expect(assign).not.toHaveBeenCalled();
  });
});
