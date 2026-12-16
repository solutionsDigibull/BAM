"use client";

// An EXISTING account accepts an invitation to join one more tenant workspace. The signed-in account
// is the proof: the API accepts only the invited address, once, with exactly the invited role. This
// page never sees a role or a tenant id from the URL, only the single-use token, which it removes
// from the address bar at once so it does not stay in history or leak through a referrer.
import { Alert, Button, Spin, Typography } from "antd";
import { useCallback, useEffect, useRef, useState } from "react";

import { SESSION_END_PATH } from "@/lib/session-ended";
import "@/components/ui-kit/account-flow.css";

type State =
  | { kind: "loading" }
  | { kind: "missing" }
  | { kind: "signin" }
  | { kind: "invalid" }
  | { kind: "joined"; name: string; roles: string[] }
  | { kind: "error" };

export function AcceptMembership() {
  const [state, setState] = useState<State>({ kind: "loading" });
  const started = useRef(false);
  const invitation = useRef<string | null>(null);
  const inFlight = useRef(false);

  const accept = useCallback(async () => {
    if (inFlight.current) return;
    const token = invitation.current;
    if (!token) return setState({ kind: "missing" });
    inFlight.current = true;
    setState({ kind: "loading" });
    try {
      const res = await fetch("/api/proxy/api/v1/memberships/accept", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ token }),
      });
      if (res.status === 401) return setState({ kind: "signin" });
      if ([404, 410].includes(res.status)) return setState({ kind: "invalid" });
      if (!res.ok) return setState({ kind: "error" });
      const joined = (await res.json()) as { name: string; roles: string[] };
      invitation.current = null;
      setState({ kind: "joined", name: joined.name, roles: joined.roles });
    } catch {
      setState({ kind: "error" });
    } finally {
      inFlight.current = false;
    }
  }, []);

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    const params = new URLSearchParams(window.location.search);
    invitation.current = params.get("token");
    window.history.replaceState(null, "", window.location.pathname); // the token leaves the URL
    void accept();
  }, [accept]);

  return (
    <main className="account-flow">
      <Typography.Title level={1}>Join a workspace</Typography.Title>
      {state.kind === "loading" && <Spin aria-label="Accepting the invitation" />}
      {state.kind === "missing" && (
        <Alert type="warning" showIcon message="This link has no invitation." />
      )}
      {state.kind === "signin" && (
        <Alert
          type="info"
          showIcon
          message="Sign in with the invited account"
          description="Sign in with the account that received this invitation, then open the link in your email again."
          action={<Button href={SESSION_END_PATH}>Sign in</Button>}
        />
      )}
      {state.kind === "invalid" && (
        <Alert
          type="error"
          showIcon
          message="This invitation cannot be used"
          description="It may have expired, been used already or been withdrawn, or it was sent to a different account than the one you are signed in with."
        />
      )}
      {state.kind === "error" && (
        <Alert
          type="error"
          showIcon
          message="Could not accept the invitation. Try again."
          description="Your invitation is preserved while this page stays open."
          action={<Button onClick={() => void accept()}>Try again</Button>}
        />
      )}
      {state.kind === "joined" && (
        <Alert
          type="success"
          showIcon
          message={`You joined ${state.name}`}
          description={`Your role there: ${state.roles.map((r) => r.replace("sbam-", "")).join(", ")}. Your access in your other workspaces is unchanged.`}
          action={
            <Button type="primary" href="/workspace?switch=1">
              Choose a workspace
            </Button>
          }
        />
      )}
    </main>
  );
}
