"use client";

import { Alert, Button, Spin, Typography } from "antd";
import { useCallback, useEffect, useRef, useState } from "react";
import "@/components/ui-kit/account-flow.css";

type State = "loading" | "missing" | "invalid" | "accepted" | "error" | "limited";

/** The invitation token never enters application storage, analytics, logs or a navigation target. */
export function AcceptInvitation() {
  const [state, setState] = useState<State>("loading");
  const token = useRef<string | null>(null);
  const started = useRef(false);
  const inFlight = useRef(false);
  const accept = useCallback(async () => {
    if (inFlight.current) return;
    if (!token.current) return setState("missing");
    inFlight.current = true;
    setState("loading");
    try {
      const response = await fetch("/api/invitations/accept", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ token: token.current }),
      });
      if (response.ok) {
        token.current = null;
        setState("accepted");
      } else if (response.status === 404) {
        token.current = null;
        setState("invalid");
      } else setState(response.status === 429 ? "limited" : "error");
    } catch {
      setState("error");
    } finally {
      inFlight.current = false;
    }
  }, []);

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    token.current = new URLSearchParams(window.location.search).get("token");
    window.history.replaceState(null, "", window.location.pathname);
    void accept();
  }, [accept]);

  return (
    <main className="account-flow">
      <Typography.Title level={1}>Accept your invitation</Typography.Title>
      {state === "loading" && <Spin aria-label="Accepting invitation" />}
      {state === "missing" && (
        <Alert
          type="warning"
          showIcon
          message="This link has no invitation"
          description="Open the complete invitation link from your email."
        />
      )}
      {state === "invalid" && (
        <Alert
          type="error"
          showIcon
          message="This invitation cannot be used"
          description="It may have expired, been withdrawn, or already been accepted. Ask your administrator for a new invitation."
        />
      )}
      {(state === "error" || state === "limited") && (
        <Alert
          type="error"
          showIcon
          message={
            state === "limited"
              ? "Too many attempts. Try again later."
              : "Could not accept the invitation"
          }
          description="Your invitation is preserved while this page stays open."
          action={<Button onClick={() => void accept()}>Try again</Button>}
        />
      )}
      {state === "accepted" && (
        <Alert
          type="success"
          showIcon
          message="Invitation accepted"
          description="Account setup may take a moment. Follow the account setup email to verify your address and set your password, then sign in."
          action={<Button href="/login">Go to sign-in</Button>}
        />
      )}
    </main>
  );
}
