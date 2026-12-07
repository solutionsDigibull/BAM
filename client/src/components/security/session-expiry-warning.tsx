"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { isProtectedPage } from "@/lib/auth-browser-policy";
import { endSession } from "@/lib/session-ended";
import {
  clockSkewMs,
  expiryState,
  POLL_MS,
  type ExpiryState,
  type SessionInfo,
} from "@/lib/session-expiry";

const SESSION = "/api/proxy/api/v1/auth/session";

/**
 * Warns before the SERVER ends the session and offers one explicit Continue. Polling reads the
 * server's expiry (a GET: never activity); only the Continue button posts, which the server counts
 * as human activity. At expiry the page leaves for sign-in; nothing here extends a session.
 */
export function SessionExpiryWarning({ enabled = true }: { enabled?: boolean }) {
  const [state, setState] = useState<ExpiryState>({ kind: "unmanaged" });
  const info = useRef<SessionInfo | null>(null);
  const skew = useRef(0);
  const busy = useRef(false);

  const apply = useCallback(() => {
    setState(expiryState(info.current, Date.now() + skew.current));
  }, []);

  const load = useCallback(
    async (method: "GET" | "POST") => {
      if (busy.current) return;
      busy.current = true;
      try {
        const res = await fetch(method === "POST" ? `${SESSION}/continue` : SESSION, {
          method,
          cache: "no-store",
          headers: method === "POST" ? { "content-type": "application/json" } : undefined,
        });
        if (res.status === 401) {
          endSession();
          return;
        }
        if (!res.ok) return;
        skew.current = clockSkewMs(res.headers.get("date"), Date.now());
        info.current = (await res.json()) as SessionInfo;
        apply();
      } catch {
        /* offline or unreachable: keep counting down to the last server time */
      } finally {
        busy.current = false;
      }
    },
    [apply],
  );

  useEffect(() => {
    if (!enabled || !isProtectedPage(window.location.pathname)) return;
    void load("GET");
    const poll = window.setInterval(() => void load("GET"), POLL_MS);
    const tick = window.setInterval(apply, 1000);
    return () => {
      window.clearInterval(poll);
      window.clearInterval(tick);
    };
  }, [enabled, load, apply]);

  useEffect(() => {
    if (state.kind === "expired") endSession();
  }, [state.kind]);

  if (state.kind !== "warn") return null;
  return (
    <div
      role="alertdialog"
      aria-modal="false"
      aria-labelledby="session-expiry-title"
      aria-describedby="session-expiry-body"
      style={{
        position: "fixed",
        right: 16,
        bottom: 16,
        zIndex: 2000,
        maxWidth: 360,
        padding: 16,
        borderRadius: 8,
        background: "#fff",
        color: "#1f1f1f",
        boxShadow: "0 6px 24px rgba(0,0,0,0.25)",
        border: "1px solid #d9d9d9",
      }}
    >
      <strong id="session-expiry-title">Your session is about to end</strong>
      <p id="session-expiry-body" style={{ margin: "8px 0 12px" }}>
        You will be signed out in {state.secondsLeft} seconds.
      </p>
      <button type="button" onClick={() => void load("POST")} autoFocus>
        Continue working
      </button>
    </div>
  );
}
