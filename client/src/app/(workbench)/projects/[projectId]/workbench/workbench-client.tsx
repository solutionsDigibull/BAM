"use client";

import dynamic from "next/dynamic";
import { useLayoutEffect, useMemo } from "react";

import { useBrowserStateScope } from "@/providers/browser-state-scope";
import { setDraftScope } from "@/workbench/lib/drafts";
import { setRunHistoryScope } from "@/workbench/lib/runHistory";
import { setUiPrivateScope } from "@/workbench/lib/store";

import { setBamApi } from "@/workbench/api/adapter";
import { setHostSession } from "@/workbench/features/login/session";
import { createSbamApi } from "@/workbench/http/sbamApi";

import { GridHost } from "./grid-host";
import { HostTheme } from "./host-theme";
import { ScopeHost } from "./scope-host";

// The workbench uses browser-only APIs (Uppy, canvas, ResizeObserver), so it is not rendered on the server.
const Workbench = dynamic(() => import("@/workbench/Workbench").then((m) => m.Workbench), {
  ssr: false,
  loading: () => <p style={{ padding: 24 }}>Loading the workbench...</p>,
});

export function WorkbenchClient({
  projectId,
  user,
  signOut,
}: {
  projectId: string;
  user: string;
  signOut: () => Promise<void>;
}) {
  const owner = useBrowserStateScope();
  const api = useMemo(() => createSbamApi(projectId), [projectId]);
  // Layout effects run before any query starts, so the API and the session are in place for the first poll.
  useLayoutEffect(() => {
    setBamApi(api);
    setDraftScope(owner, projectId);
    setRunHistoryScope(owner, projectId);
    setUiPrivateScope(owner, projectId);
    return () => {
      setBamApi(null);
      setDraftScope(null, null);
      setRunHistoryScope(null, null);
      setUiPrivateScope(null, null);
    };
  }, [api, owner, projectId]);
  // A display-name or server-action reference refresh is not a private-data boundary.
  useLayoutEffect(() => {
    setHostSession({ email: user, signOut: () => void signOut() });
    return () => setHostSession({ email: null, signOut: () => {} });
  }, [user, signOut]);
  return (
    <HostTheme>
      <div key={`${owner ?? "unknown"}:${projectId}`} style={{ height: "100vh" }}>
        <Workbench />
        <ScopeHost projectId={projectId} />
        <GridHost projectId={projectId} />
      </div>
    </HostTheme>
  );
}
