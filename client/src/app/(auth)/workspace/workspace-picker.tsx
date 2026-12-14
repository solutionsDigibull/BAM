"use client";

// After sign-in: none -> no customer access, exactly one -> automatic, several -> pick. The choice is
// validated by the API (BAM's own membership rows) and stored server-side as an httpOnly context; this
// page only asks. A switch ends in a FULL navigation so the in-memory query cache, open streams and
// subscriptions of the previous workspace are discarded with the document.
import { Alert, Button, List, Spin, Typography } from "antd";
import { useCallback, useEffect, useRef, useState } from "react";

import {
  clearTenantScopedBrowserState,
  workspaceLanding,
  type SelectedWorkspace,
  type WorkspaceOption,
} from "@/lib/tenant-workspace";

type Listing = {
  decision: "deny" | "auto" | "pick";
  workspaces: WorkspaceOption[];
  current: string | null;
};
type State =
  | { kind: "loading" }
  | { kind: "deny" }
  | { kind: "pick"; workspaces: WorkspaceOption[]; current: string | null }
  | { kind: "verify" }
  | { kind: "error"; message: string };

export function WorkspacePicker() {
  const [state, setState] = useState<State>({ kind: "loading" });
  const [busy, setBusy] = useState<string | null>(null);
  const started = useRef(false);

  const choose = useCallback(async (tenantId: string) => {
    setBusy(tenantId);
    try {
      const res = await fetch("/api/workspace", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ tenant_id: tenantId }),
      });
      if (res.status === 401 && (res.headers.get("www-authenticate") ?? "").includes("max_age")) {
        setState({ kind: "verify" }); // entering a privileged workspace needs a recent sign-in
        return;
      }
      if (!res.ok) {
        setState({ kind: "error", message: "That workspace is not available to this account." });
        return;
      }
      const chosen = (await res.json()) as SelectedWorkspace;
      clearTenantScopedBrowserState(window.localStorage);
      window.location.assign(workspaceLanding(chosen.roles));
    } catch {
      setState({ kind: "error", message: "Could not reach the server. Try again." });
    } finally {
      setBusy(null);
    }
  }, []);

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    const switching = new URLSearchParams(window.location.search).has("switch");
    void (async () => {
      try {
        const res = await fetch("/api/workspace", { cache: "no-store" });
        if (res.status === 401) return void window.location.replace("/login");
        if (res.status === 404) return void window.location.replace("/"); // selection not enabled
        if (!res.ok) return setState({ kind: "error", message: "Workspaces are unavailable." });
        const list = (await res.json()) as Listing;
        if (list.decision === "deny" || list.workspaces.length === 0)
          return setState({ kind: "deny" });
        const target =
          list.workspaces.find((w) => w.tenant_id === (list.current ?? "")) ?? list.workspaces[0];
        if (!target) return setState({ kind: "deny" });
        if (list.current && !switching) {
          return void window.location.assign(workspaceLanding(target.roles));
        }
        if (list.decision === "auto") return void choose(target.tenant_id);
        setState({ kind: "pick", workspaces: list.workspaces, current: list.current });
      } catch {
        setState({ kind: "error", message: "Could not reach the server. Try again." });
      }
    })();
  }, [choose]);

  return (
    <main style={{ maxWidth: 480, margin: "10vh auto", padding: 24 }}>
      <Typography.Title level={3}>Choose a workspace</Typography.Title>
      {state.kind === "loading" && <Spin aria-label="Loading workspaces" />}
      {state.kind === "deny" && (
        <Alert
          type="warning"
          showIcon
          message="No workspace is available"
          description="This account is not a member of any active workspace. Ask your administrator."
        />
      )}
      {state.kind === "verify" && (
        <Alert
          type="info"
          showIcon
          message="Verify your sign-in"
          description="Entering this workspace needs a recent sign-in."
          action={<Button href="/login">Sign in again</Button>}
        />
      )}
      {state.kind === "error" && <Alert type="error" showIcon message={state.message} />}
      {state.kind === "pick" && (
        <List
          bordered
          dataSource={state.workspaces}
          renderItem={(w) => (
            <List.Item
              actions={[
                <Button
                  key="open"
                  type={w.tenant_id === state.current ? "default" : "primary"}
                  loading={busy === w.tenant_id}
                  disabled={busy !== null}
                  onClick={() => void choose(w.tenant_id)}
                >
                  {w.tenant_id === state.current ? "Current" : "Open"}
                </Button>,
              ]}
            >
              <List.Item.Meta
                title={w.name}
                description={w.roles.map((r) => r.replace("sbam-", "")).join(", ")}
              />
            </List.Item>
          )}
        />
      )}
    </main>
  );
}
