// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const enterPortal = vi.hoisted(() => vi.fn());
vi.mock("@/app/(auth)/actions", () => ({ signOut: vi.fn(),
  enterWorkspacePortal: enterPortal }));

import { WorkspacePicker } from "./workspace-picker";

const T1 = "0f8fad5b-d9cb-469f-a165-70867728950e";
const T2 = "11111111-1111-4111-8111-111111111111";
const W1 = { tenant_id: T1, name: "Alpha", roles: ["sbam-admin"] };
const W2 = { tenant_id: T2, name: "Beta", roles: ["sbam-fde"] };
const reply = (body: unknown, status = 200, headers: Record<string, string> = {}) =>
  new Response(
    JSON.stringify(
      body && typeof body === "object" && "decision" in body ? { portal: "admin", ...body } : body,
    ),
    {
      status,
      headers: { "content-type": "application/json", ...headers },
    },
  );

const assign = vi.fn();
const replace = vi.fn();
const fetchMock = vi.fn<typeof fetch>();

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
  fetchMock.mockReset();
  enterPortal.mockReset();
  assign.mockReset();
  replace.mockReset();
  Object.defineProperty(window, "location", {
    configurable: true,
    value: { assign, replace, search: "" },
  });
  window.localStorage.setItem("sbam-admin-search-history-v1", '["secret query"]');
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("workspace picker", () => {
  it.each([
    ["admin", W2],
    ["fde", W1],
  ] as const)(
    "reauthorizes %s before crossing a workspace portal without selecting with the old client",
    async (portal, target) => {
      fetchMock.mockResolvedValueOnce(
        reply({ decision: "pick", workspaces: [W1, W2], current: null, portal }),
      );
      render(<WorkspacePicker />);
      fireEvent.click(await screen.findByRole("button", { name: `Open ${target.name}` }));
      await waitFor(() => expect(enterPortal).toHaveBeenCalledTimes(1));
      const data = enterPortal.mock.calls[0]![0] as FormData;
      expect(data.get("portal")).toBe(portal === "admin" ? "fde" : "admin");
      expect(data.get("tenant_id")).toBe(target.tenant_id);
      expect(fetchMock).toHaveBeenCalledTimes(1);
      expect(assign).not.toHaveBeenCalled();
      expect(window.localStorage.getItem("sbam-admin-search-history-v1")).toBeNull();
    },
  );

  it("keeps the FDE client when both roles are usable in the selected workspace", async () => {
    const both = { ...W1, roles: ["sbam-admin", "sbam-fde"] };
    fetchMock
      .mockResolvedValueOnce(
        reply({ decision: "auto", workspaces: [both], current: null, portal: "fde" }),
      )
      .mockResolvedValueOnce(reply(both));
    render(<WorkspacePicker />);
    await waitFor(() => expect(assign).toHaveBeenCalledWith("/projects"));
    expect(enterPortal).not.toHaveBeenCalled();
  });

  it("returns to a valid selected-workspace resource and refuses a foreign tenant hint", async () => {
    window.location.search = `?tenant=${T1}&next=%2Fadmin%2Fusers`;
    fetchMock
      .mockResolvedValueOnce(reply({ decision: "pick", workspaces: [W1, W2], current: null }))
      .mockResolvedValueOnce(reply(W1));
    render(<WorkspacePicker />);
    await waitFor(() => expect(assign).toHaveBeenCalledWith("/admin/users"));
    cleanup();
    assign.mockClear();
    window.location.search = "?tenant=22222222-2222-4222-8222-222222222222";
    fetchMock.mockResolvedValueOnce(
      reply({ decision: "pick", workspaces: [W1, W2], current: null }),
    );
    render(<WorkspacePicker />);
    expect(
      await screen.findByText("That workspace is not available to this account."),
    ).toBeTruthy();
    expect(assign).not.toHaveBeenCalled();
  });

  it("can retry a transient listing failure", async () => {
    fetchMock
      .mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValueOnce(reply({ decision: "pick", workspaces: [W1, W2], current: null }));
    render(<WorkspacePicker />);
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("button", { name: "Open Alpha" })).toBeTruthy();
  });

  it("ws20 no eligible workspace is a clear denial, never a default", async () => {
    fetchMock.mockResolvedValue(reply({ decision: "deny", workspaces: [], current: null }));
    render(<WorkspacePicker />);
    expect(await screen.findByText("No workspace is available")).toBeTruthy();
    expect(assign).not.toHaveBeenCalled();
  });

  it("ws21 exactly one workspace is selected automatically", async () => {
    fetchMock
      .mockResolvedValueOnce(
        reply({ decision: "auto", workspaces: [W2], current: null, portal: "fde" }),
      )
      .mockResolvedValueOnce(reply(W2));
    render(<WorkspacePicker />);
    await waitFor(() => expect(assign).toHaveBeenCalledWith("/projects"));
    const post = fetchMock.mock.calls[1]!;
    expect(JSON.parse(String(post[1]?.body))).toEqual({ tenant_id: T2 });
  });

  it("ws22 several workspaces show a picker; choosing one clears tenant state and navigates fully", async () => {
    fetchMock
      .mockResolvedValueOnce(reply({ decision: "pick", workspaces: [W1, W2], current: null }))
      .mockResolvedValueOnce(reply(W1));
    render(<WorkspacePicker />);
    expect(await screen.findByText("Alpha")).toBeTruthy();
    expect(assign).not.toHaveBeenCalled();
    fireEvent.click(screen.getAllByRole("button", { name: /^Open / })[0]!);
    await waitFor(() => expect(assign).toHaveBeenCalledWith("/admin/projects"));
    expect(window.localStorage.getItem("sbam-admin-search-history-v1")).toBeNull();
  });

  it("ws23 a switch request shows the picker even when a workspace is current", async () => {
    window.location.search = "?switch=1";
    fetchMock.mockResolvedValueOnce(reply({ decision: "pick", workspaces: [W1, W2], current: T1 }));
    render(<WorkspacePicker />);
    expect(await screen.findByText("Beta")).toBeTruthy();
    expect(screen.getByRole("button", { name: /^Current / })).toBeTruthy();
    expect(assign).not.toHaveBeenCalled();
  });

  it("ws24 a current selection without ?switch just continues", async () => {
    fetchMock.mockResolvedValueOnce(reply({ decision: "pick", workspaces: [W1, W2], current: T1 }));
    render(<WorkspacePicker />);
    await waitFor(() => expect(assign).toHaveBeenCalledWith("/admin/projects"));
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("ws25 a privileged workspace that needs fresh authentication asks for it and does not enter", async () => {
    fetchMock
      .mockResolvedValueOnce(reply({ decision: "pick", workspaces: [W1, W2], current: null }))
      .mockResolvedValueOnce(
        reply({ title: "x" }, 401, {
          "www-authenticate": 'Bearer error="insufficient_user_authentication", max_age="900"',
        }),
      );
    render(<WorkspacePicker />);
    fireEvent.click((await screen.findAllByRole("button", { name: /^Open / }))[0]!);
    expect(await screen.findByText("Verify your sign-in")).toBeTruthy();
    expect(assign).not.toHaveBeenCalled();
  });

  it("ws26 no session goes to login; a server without selection continues normally", async () => {
    fetchMock.mockResolvedValueOnce(reply({}, 401));
    render(<WorkspacePicker />);
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/api/session/end"));
    cleanup();
    replace.mockReset();
    fetchMock.mockResolvedValueOnce(reply({}, 404));
    render(<WorkspacePicker />);
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/"));
  });

  it("ws27 a refused selection stays on the page with an error", async () => {
    fetchMock
      .mockResolvedValueOnce(reply({ decision: "pick", workspaces: [W1, W2], current: null }))
      .mockResolvedValueOnce(reply({}, 404));
    render(<WorkspacePicker />);
    fireEvent.click((await screen.findAllByRole("button", { name: /^Open / }))[0]!);
    expect(
      await screen.findByText("That workspace is not available to this account."),
    ).toBeTruthy();
    expect(assign).not.toHaveBeenCalled();
  });
});
