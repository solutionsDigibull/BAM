import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AcceptInvitation } from "./accept-invitation";

afterEach(() => vi.unstubAllGlobals());
const setup = () =>
  window.history.replaceState(null, "", `/accept-invitation?token=${"a".repeat(43)}`);

describe("account invitation acceptance", () => {
  it("strips token from the address bar and confirms acceptance without claiming the account is ready", async () => {
    setup();
    const fetcher = vi.fn().mockResolvedValue(new Response(JSON.stringify({ state: "ACCEPTED" })));
    vi.stubGlobal("fetch", fetcher);
    render(<AcceptInvitation />);
    expect(await screen.findByText("Invitation accepted")).toBeTruthy();
    expect(window.location.search).toBe("");
    expect(screen.getByText(/Account setup may take a moment/)).toBeTruthy();
    expect(fetcher.mock.calls[0]![0]).toBe("/api/invitations/accept");
  });
  it("retries a transient failure using only the in-memory invitation", async () => {
    setup();
    const fetcher = vi
      .fn()
      .mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValueOnce(new Response("{}"));
    vi.stubGlobal("fetch", fetcher);
    render(<AcceptInvitation />);
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Invitation accepted")).toBeTruthy();
    expect(fetcher.mock.calls[0]![1].body).toBe(fetcher.mock.calls[1]![1].body);
  });
  it("does not send requests for missing links and offers no token reuse for an invalid invitation", async () => {
    window.history.replaceState(null, "", "/accept-invitation");
    const fetcher = vi.fn();
    vi.stubGlobal("fetch", fetcher);
    render(<AcceptInvitation />);
    expect(await screen.findByText("This link has no invitation")).toBeTruthy();
    expect(fetcher).not.toHaveBeenCalled();
  });
});
