"use client";

// After sign-in: none -> no customer access, exactly one -> automatic, several -> pick. The choice is
// validated by the API (BAM's own membership rows) and stored server-side as an httpOnly context; this
// page only asks. A switch ends in a FULL navigation so the in-memory query cache, open streams and
// subscriptions of the previous workspace are discarded with the document.
import { useCallback, useEffect, useRef, useState } from "react";

import { enterWorkspacePortal, signOut } from "@/app/(auth)/actions";
import { SESSION_END_PATH } from "@/lib/session-ended";
import { safeCallback } from "@/lib/landing";

import {
  clearTenantScopedBrowserState,
  isTenantId,
  workspaceLanding,
  workspacePortal,
  type WorkspacePortal,
  type SelectedWorkspace,
  type WorkspaceOption,
} from "@/lib/tenant-workspace";

type Listing = {
  decision: "deny" | "auto" | "pick";
  workspaces: WorkspaceOption[];
  current: string | null;
  portal: WorkspacePortal;
};
type State =
  | { kind: "loading" }
  | { kind: "auto"; name: string }
  | { kind: "deny"; portal?: WorkspacePortal }
  | { kind: "pick"; workspaces: WorkspaceOption[]; current: string | null }
  | { kind: "verify"; tenantId: string; portal: WorkspacePortal; acr?: string }
  | { kind: "error"; message: string };

export function WorkspacePicker() {
  const [state, setState] = useState<State>({ kind: "loading" });
  const [busy, setBusy] = useState<string | null>(null);
  const started = useRef(false);
  const activePortal = useRef<WorkspacePortal | undefined>(undefined);
  const options = useRef<WorkspaceOption[]>([]);
  const inFlight = useRef(false);
  const heading = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    if (state.kind !== "loading") heading.current?.focus();
  }, [state.kind]);

  const enter = useCallback(async (workspace: SelectedWorkspace) => {
    clearTenantScopedBrowserState(window.localStorage);
    const target = workspacePortal(workspace.roles, activePortal.current);
    const next = safeCallback(new URLSearchParams(window.location.search).get("next"), target);
    if (activePortal.current && target !== activePortal.current) {
      const form = new FormData();
      form.set("portal", target);
      form.set("tenant_id", workspace.tenant_id);
      if (next) form.set("next", next);
      await enterWorkspacePortal(form);
      return;
    }
    window.location.assign(next ?? workspaceLanding(workspace.roles, activePortal.current));
  }, []);

  const choose = useCallback(
    async (tenantId: string) => {
      if (inFlight.current) return;
      inFlight.current = true;
      setBusy(tenantId);
      try {
        const candidate = options.current.find((workspace) => workspace.tenant_id === tenantId);
        if (
          candidate &&
          activePortal.current &&
          workspacePortal(candidate.roles, activePortal.current) !== activePortal.current
        ) {
          await enter(candidate);
          return;
        }
        const res = await fetch("/api/workspace", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ tenant_id: tenantId }),
        });
        const challenge = res.headers.get("www-authenticate") ?? "";
        if (res.status === 401 && challenge.includes("insufficient_user_authentication")) {
          setState({
            kind: "verify",
            tenantId,
            portal: workspacePortal(candidate?.roles ?? [], activePortal.current),
            acr: /acr_values="([12])"/.exec(challenge)?.[1],
          });
          return;
        }
        if (res.status === 401) return void window.location.replace(SESSION_END_PATH);
        if (res.status === 409) {
          const changed = (await res.json()) as {
            code?: string;
            portal?: WorkspacePortal;
            tenant_id?: string;
          };
          if (
            changed.code === "PORTAL_SWITCH_REQUIRED" &&
            (changed.portal === "admin" || changed.portal === "fde") &&
            changed.tenant_id === tenantId
          ) {
            clearTenantScopedBrowserState(window.localStorage);
            const form = new FormData();
            form.set("portal", changed.portal);
            form.set("tenant_id", tenantId);
            const next = safeCallback(
              new URLSearchParams(window.location.search).get("next"),
              changed.portal,
            );
            if (next) form.set("next", next);
            await enterWorkspacePortal(form);
            return;
          }
        }
        if (!res.ok) {
          setState({ kind: "error", message: "That workspace is not available to this account." });
          return;
        }
        const chosen = (await res.json()) as SelectedWorkspace;
        await enter(chosen);
      } catch {
        setState({ kind: "error", message: "Could not reach the server. Try again." });
      } finally {
        inFlight.current = false;
        setBusy(null);
      }
    },
    [enter],
  );

  const load = useCallback(async () => {
    setState({ kind: "loading" });
    const switching = new URLSearchParams(window.location.search).has("switch");
    try {
      const res = await fetch("/api/workspace", { cache: "no-store" });
      if (res.status === 401) return void window.location.replace(SESSION_END_PATH);
      if (res.status === 404) return void window.location.replace("/"); // selection not enabled
      if (!res.ok) return setState({ kind: "error", message: "Workspaces are unavailable." });
      const list = (await res.json()) as Listing;
      if (list.portal !== "admin" && list.portal !== "fde")
        return void window.location.replace(SESSION_END_PATH);
      activePortal.current = list.portal;
      const next = new URLSearchParams(window.location.search).get("next");
      const required = safeCallback(next, "admin")
        ? "sbam-admin"
        : safeCallback(next, "fde")
          ? "sbam-fde"
          : undefined;
      const workspaces = required
        ? list.workspaces.filter((workspace) => workspace.roles.includes(required))
        : list.workspaces;
      options.current = workspaces;
      if (list.decision === "deny" || workspaces.length === 0)
        return setState({
          kind: "deny",
          portal: required === "sbam-admin" ? "admin" : required === "sbam-fde" ? "fde" : undefined,
        });
      const current = workspaces.some((workspace) => workspace.tenant_id === list.current)
        ? list.current
        : null;
      const target = workspaces.find((w) => w.tenant_id === (current ?? "")) ?? workspaces[0];
      if (!target) return setState({ kind: "deny" });
      const requested = new URLSearchParams(window.location.search).get("tenant");
      if (requested) {
        const desired =
          isTenantId(requested) &&
          workspaces.find((workspace) => workspace.tenant_id === requested);
        if (!desired)
          return setState({
            kind: "error",
            message: "That workspace is not available to this account.",
          });
        return void (await choose(desired.tenant_id));
      }
      if (current && !switching) {
        return void (await enter(target));
      }
      if (list.decision === "auto" || workspaces.length === 1) {
        setState({ kind: "auto", name: target.name });
        return void choose(target.tenant_id);
      }
      setState({ kind: "pick", workspaces, current });
    } catch {
      setState({ kind: "error", message: "Could not reach the server. Try again." });
    }
  }, [choose, enter]);

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    void load();
  }, [load]);

  const roleLabel = (role: string) =>
    ({ admin: "Admin", fde: "FDE", "super-admin": "Super-admin" })[role.replace("sbam-", "")] ??
    role.replace("sbam-", "");
  const portalName = (portal?: WorkspacePortal) => (portal === "admin" ? "Admin" : "FDE");
  const title =
    state.kind === "loading"
      ? "Signing you in"
      : state.kind === "auto"
        ? "Opening your workspace"
        : state.kind === "deny"
          ? "No workspace is available"
          : state.kind === "verify"
            ? "Verify your sign-in"
            : state.kind === "error"
              ? "We could not open your workspace"
              : "Choose a workspace";
  const lede =
    state.kind === "loading"
      ? "Checking which workspaces your account can open."
      : state.kind === "auto"
        ? `${state.name} is your only workspace. Taking you there now.`
        : state.kind === "pick"
          ? "Your account can open more than one workspace. Choose where to work."
          : undefined;

  return (
    <div className="login-ws">
      <h1 className="login-title" ref={heading} tabIndex={-1}>
        {title}
      </h1>
      {lede && (
        <p
          className="login-lede"
          role={state.kind === "loading" || state.kind === "auto" ? "status" : undefined}
        >
          {state.kind === "loading" || state.kind === "auto" ? (
            <span className="login-spinner" aria-hidden="true" />
          ) : null}
          {lede}
        </p>
      )}
      {state.kind === "deny" && (
        <>
          <div className="login-alert" role="alert">
            <span>
              {state.portal
                ? `No active ${portalName(state.portal)} workspace is available for this account.`
                : "No active workspace is available for this account."}
            </span>
          </div>
          <p className="login-hint">
            Ask your administrator to add you to a workspace, then sign in again.
          </p>
          <div className="login-ws-actions">
            {state.portal && (
              <a className="login-secondary" href="/workspace?switch=1">
                Choose another workspace
              </a>
            )}
            <form action={signOut}>
              <button type="submit" className="login-secondary">
                Sign out
              </button>
            </form>
          </div>
        </>
      )}
      {state.kind === "verify" && (
        <form action={enterWorkspacePortal} className="login-ws-actions">
          <p className="login-lede">
            {state.acr === "2"
              ? "Entering this workspace needs a recent multi-factor sign-in."
              : "Entering this workspace needs a recent sign-in."}
          </p>
          <input type="hidden" name="portal" value={state.portal} />
          <input type="hidden" name="tenant_id" value={state.tenantId} />
          <input type="hidden" name="verify" value="1" />
          {state.acr && <input type="hidden" name="acr" value={state.acr} />}
          <input
            type="hidden"
            name="next"
            value={new URLSearchParams(window.location.search).get("next") ?? ""}
          />
          <button type="submit" className="login-submit">
            Verify sign-in
          </button>
        </form>
      )}
      {state.kind === "error" && (
        <>
          <div className="login-alert" role="alert">
            <span>{state.message}</span>
          </div>
          <div className="login-ws-actions">
            <button type="button" className="login-submit" onClick={() => void load()}>
              Try again
            </button>
            <form action={signOut}>
              <button type="submit" className="login-secondary">
                Sign out
              </button>
            </form>
          </div>
        </>
      )}
      {state.kind === "pick" && (
        <ul className="login-ws-list" aria-label="Workspaces you can open">
          {state.workspaces.map((w) => {
            const current = w.tenant_id === state.current;
            const opening = busy === w.tenant_id;
            return (
              <li key={w.tenant_id}>
                <button
                  type="button"
                  className="login-ws-option"
                  aria-label={`${current ? "Current" : "Open"} ${w.name}`}
                  aria-describedby={`ws-meta-${w.tenant_id}`}
                  aria-current={current || undefined}
                  aria-busy={opening || undefined}
                  disabled={busy !== null}
                  onClick={() => void choose(w.tenant_id)}
                >
                  <span className="login-ws-name">{w.name}</span>
                  <span className="login-ws-meta" id={`ws-meta-${w.tenant_id}`}>
                    {w.roles.map(roleLabel).join(", ")}
                  </span>
                  <span className="login-ws-state">
                    {opening ? "Opening…" : current ? "Current workspace" : "Open"}
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
