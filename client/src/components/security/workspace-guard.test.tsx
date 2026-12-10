// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { WorkspaceGuard } from "./workspace-guard";

const T = "0f8fad5b-d9cb-469f-a165-70867728950e";
const base = vi.fn<typeof fetch>();
let original: typeof fetch;

beforeEach(() => {
  original = window.fetch;
  base.mockReset();
  base.mockResolvedValue(new Response("{}", { status: 200 }));
  window.fetch = base;
});
afterEach(() => {
  cleanup();
  window.fetch = original;
});

const sentHeaders = (n = 0) => new Headers(base.mock.calls[n]![1]?.headers);

describe("workspace guard", () => {
  it("ws30 adds the expected workspace to API-proxy calls only", async () => {
    render(<WorkspaceGuard tenantId={T} />);
    await window.fetch("/api/proxy/api/v1/me");
    await window.fetch("/api/workspace");
    await window.fetch("https://other.example/api/proxy/x");
    expect(sentHeaders(0).get("x-bam-workspace-id")).toBe(T);
    expect(base.mock.calls[1]![1]).toBeUndefined(); // not the proxy: untouched
    expect(base.mock.calls[2]![1]).toBeUndefined(); // another origin: untouched
  });

  it("ws31 keeps the caller's own headers and never overrides an explicit expectation", async () => {
    render(<WorkspaceGuard tenantId={T} />);
    await window.fetch("/api/proxy/api/v1/x", { headers: { "if-match": '"3"' } });
    expect(sentHeaders(0).get("if-match")).toBe('"3"');
    await window.fetch("/api/proxy/api/v1/x", { headers: { "x-bam-workspace-id": "explicit" } });
    expect(sentHeaders(1).get("x-bam-workspace-id")).toBe("explicit");
  });

  it("ws32 a 409 'Workspace changed' stops the page and asks for a reload", async () => {
    base.mockResolvedValueOnce(
      new Response(JSON.stringify({ title: "Workspace changed" }), {
        status: 409,
        headers: { "content-type": "application/problem+json" },
      }),
    );
    render(<WorkspaceGuard tenantId={T} />);
    const res = await window.fetch("/api/proxy/api/v1/me");
    expect(res.status).toBe(409); // the caller still sees the real response
    await waitFor(() => expect(screen.getByRole("alert").textContent).toContain("Reload"));
  });

  it("ws33 any other 409 is not mistaken for a workspace change", async () => {
    base.mockResolvedValueOnce(
      new Response(JSON.stringify({ title: "Version conflict" }), { status: 409 }),
    );
    render(<WorkspaceGuard tenantId={T} />);
    await window.fetch("/api/proxy/api/v1/x");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("ws34 without a workspace nothing is patched, and unmounting restores fetch", () => {
    const { unmount } = render(<WorkspaceGuard tenantId={null} />);
    expect(window.fetch).toBe(base);
    cleanup();
    render(<WorkspaceGuard tenantId={T} />);
    expect(window.fetch).not.toBe(base);
    unmount();
    cleanup();
    expect(window.fetch).toBe(base);
  });
});
