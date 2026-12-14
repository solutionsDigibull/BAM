// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AcceptMembership } from "./accept-membership";

const fetchMock = vi.fn<typeof fetch>();
const reply = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const TOKEN = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
  fetchMock.mockReset();
  window.history.replaceState(null, "", `/accept-membership?token=${TOKEN}`);
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("accept membership", () => {
  it("retries a transient failure with the in-memory token after removing it from the URL", async () => {
    fetchMock
      .mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValueOnce(reply({ name: "Gamma", roles: ["sbam-fde"] }));
    render(<AcceptMembership />);
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("You joined Gamma")).toBeTruthy();
    expect(window.location.search).toBe("");
    expect(fetchMock.mock.calls.map(([, init]) => JSON.parse(String(init?.body)))).toEqual([
      { token: TOKEN },
      { token: TOKEN },
    ]);
  });
  it("mem20 posts only the token, then removes it from the address bar", async () => {
    fetchMock.mockResolvedValue(reply({ tenant_id: "t", name: "Gamma", roles: ["sbam-fde"] }));
    render(<AcceptMembership />);
    expect(await screen.findByText("You joined Gamma")).toBeTruthy();
    const [url, init] = fetchMock.mock.calls[0]!;
    expect(String(url)).toBe("/api/proxy/api/v1/memberships/accept");
    expect(JSON.parse(String(init?.body))).toEqual({ token: TOKEN });
    expect(window.location.search).toBe("");
    expect(screen.getByText(/Your access in your other workspaces is unchanged/)).toBeTruthy();
  });

  it("mem21 a link with no token makes no request", async () => {
    window.history.replaceState(null, "", "/accept-membership");
    render(<AcceptMembership />);
    expect(await screen.findByText("This link has no invitation.")).toBeTruthy();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("mem22 not signed in asks for the invited account; an unusable invitation says so once", async () => {
    fetchMock.mockResolvedValueOnce(reply({}, 401));
    render(<AcceptMembership />);
    expect(await screen.findByText("Sign in with the invited account")).toBeTruthy();
    cleanup();
    window.history.replaceState(null, "", `/accept-membership?token=${TOKEN}`);
    fetchMock.mockResolvedValueOnce(reply({}, 404));
    render(<AcceptMembership />);
    await waitFor(() => expect(screen.getByText("This invitation cannot be used")).toBeTruthy());
  });
});
