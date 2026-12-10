"use client";

// Stale-workspace protection for every API call the page makes. The server renders this page for ONE
// tenant workspace (the tenant id comes from the server-issued context, not from anything the page
// can set). Every request to the API proxy carries that id as `x-bam-workspace-id`; if another tab
// has switched workspace since, the API answers 409 "Workspace changed" instead of silently
// answering in the other tenant, and this guard stops the page and asks for a reload. The header is a
// hint for refusing stale pages, never authority: the server-signed cookie context decides.
import { useEffect, useState } from "react";

import { EXPECTED_HEADER } from "@/lib/tenant-workspace";

const PROXY = "/api/proxy/";

function targetsProxy(input: RequestInfo | URL): boolean {
  try {
    const raw = input instanceof Request ? input.url : input.toString();
    const url = new URL(raw, window.location.origin);
    return url.origin === window.location.origin && url.pathname.startsWith(PROXY);
  } catch {
    return false;
  }
}

export function WorkspaceGuard({ tenantId }: { tenantId: string | null }) {
  const [stale, setStale] = useState(false);

  useEffect(() => {
    if (!tenantId) return;
    const original = window.fetch;
    const guarded: typeof fetch = async (input, init) => {
      if (!targetsProxy(input)) return original(input, init);
      const headers = new Headers(
        init?.headers ?? (input instanceof Request ? input.headers : undefined),
      );
      if (!headers.has(EXPECTED_HEADER)) headers.set(EXPECTED_HEADER, tenantId);
      const response = await original(input, { ...init, headers });
      if (response.status === 409) {
        const problem = (await response
          .clone()
          .json()
          .catch(() => null)) as { title?: string } | null;
        if (problem?.title === "Workspace changed") setStale(true);
      }
      return response;
    };
    window.fetch = guarded;
    return () => {
      if (window.fetch === guarded) window.fetch = original;
    };
  }, [tenantId]);

  if (!stale) return null;
  return (
    <div
      role="alert"
      style={{
        position: "fixed",
        inset: "0 0 auto 0",
        zIndex: 2000,
        padding: "12px 16px",
        background: "#fff7e6",
        borderBottom: "1px solid #ffd591",
        display: "flex",
        gap: 12,
        alignItems: "center",
        justifyContent: "center",
      }}
    >
      <span>Your workspace was changed in another tab. Reload to continue.</span>
      <button type="button" onClick={() => window.location.reload()}>
        Reload
      </button>
    </div>
  );
}
