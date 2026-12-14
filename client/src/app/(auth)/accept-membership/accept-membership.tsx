"use client";

// An EXISTING account accepts an invitation to join one more tenant workspace. The signed-in account
// is the proof: the API accepts only the invited address, once, with exactly the invited role. This
// page never sees a role or a tenant id from the URL, only the single-use token, which it removes
// from the address bar at once so it does not stay in history or leak through a referrer.
import { Alert, Button, Spin, Typography } from "antd";
import { useEffect, useRef, useState } from "react";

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

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    const params = new URLSearchParams(window.location.search);
    const token = params.get("token");
    window.history.replaceState(null, "", window.location.pathname); // the token leaves the URL
    void (async () => {
      if (!token) return setState({ kind: "missing" });
      try {
        const res = await fetch("/api/proxy/api/v1/memberships/accept", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ token }),
        });
        if (res.status === 401) return setState({ kind: "signin" });
        if (res.status === 404) return setState({ kind: "invalid" });
        if (!res.ok) return setState({ kind: "error" });
        const joined = (await res.json()) as { name: string; roles: string[] };
        setState({ kind: "joined", name: joined.name, roles: joined.roles });
      } catch {
        setState({ kind: "error" });
      }
    })();
  }, []);

  return (
    <main style={{ maxWidth: 480, margin: "10vh auto", padding: 24 }}>
      <Typography.Title level={3}>Join a workspace</Typography.Title>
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
          action={<Button href="/login">Sign in</Button>}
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
        <Alert type="error" showIcon message="Could not reach the server. Try again." />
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
