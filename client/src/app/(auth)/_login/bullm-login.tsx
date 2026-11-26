"use client";

import { useEffect, useRef, useState } from "react";

import { MAX_LOGIN_HINT } from "@/lib/login-hint";

import { devSignIn, keycloakSignIn } from "../actions";
import panel from "./assets/bull-panel.png";
import wordmarkDark from "./assets/bullm-wordmark-dark.png";
import wordmarkLight from "./assets/bullm-wordmark-light.png";
import { LOGIN_MESSAGES } from "./login-messages";
import "./login.css";

const ERRORS: Record<string, string> = {
  WrongPortal: "This account cannot use this portal. Sign in through the portal for your role.",
  NoRole: "This account has no SBAM role. Ask your Admin for access.",
  Configuration: "Sign-in is unavailable, try again later.", // Keycloak unreachable
  UsernameRequired: "Username or email is required.", // the server's check, when the form was sent without JS
  UsernameTooLong: "Username or email is too long.", // the server's check (#1158), past the field's maxlength
};

// BUG-01 (#1109): Keycloak is never asked for an empty username.
const USERNAME_REQUIRED = "Username or email is required";

// Development sign-in per portal (SBAM_DEV_AUTH=1, Keycloak off).
const PORTALS = {
  admin: {
    dev: [
      { roles: "sbam-admin", label: "Sign in as Admin" },
      { roles: "super-admin", label: "Sign in as Super-admin" },
    ],
    other: { href: "/login-fde", label: "FDE? Use the FDE login" },
    panel: "Admin workspace highlights",
  },
  fde: {
    dev: [
      { roles: "sbam-fde", label: "Sign in as FDE" },
      { roles: "sbam-admin,sbam-fde", label: "Sign in as Admin + FDE" },
    ],
    other: { href: "/login-admin", label: "Admin? Use the Admin login" },
    panel: "FDE workspace highlights",
  },
} as const;

const Alert = () => (
  <svg
    width="15"
    height="15"
    viewBox="0 0 16 16"
    fill="none"
    stroke="currentColor"
    strokeWidth="1.6"
    strokeLinecap="round"
    strokeLinejoin="round"
    aria-hidden
  >
    <circle cx="8" cy="8" r="6.2" />
    <path d="M8 4.6v4M8 11.2v.1" />
  </svg>
);

const Arrow = ({ dir }: { dir: "left" | "right" }) => (
  <svg
    width="20"
    height="20"
    viewBox="0 0 16 16"
    fill="none"
    stroke="currentColor"
    strokeWidth="1.8"
    strokeLinecap="round"
    strokeLinejoin="round"
    aria-hidden
  >
    {dir === "left" ? <path d="M13 8H3m4-4L3 8l4 4" /> : <path d="M3 8h10M9 4l4 4-4 4" />}
  </svg>
);

/**
 * The Admin and FDE sign-in, in the BuLLM look (#719, #785). The password is never typed here: "Sign in" goes to Keycloak, which asks for
 * it on its own page. A username or email typed here travels to Keycloak as a hint, so its form arrives filled in.
 * Keycloak accepts either, so its format is not checked here; it must not be empty (#1109): an empty field shows
 * an inline error and nothing is sent.
 */
export function BullmLogin({
  portal,
  enabled,
  keycloak = false,
  error,
  reference,
  callbackUrl,
}: {
  portal: keyof typeof PORTALS;
  /** Development sign-in (SBAM_DEV_AUTH=1): the role buttons stay for local work without Keycloak. */
  enabled: boolean;
  keycloak?: boolean;
  error?: string;
  reference?: string;
  callbackUrl?: string;
}) {
  const [username, setUsername] = useState("");
  const [missing, setMissing] = useState(false);
  const usernameRef = useRef<HTMLInputElement>(null);
  const { dev, other, panel } = PORTALS[portal];

  return (
    <main className="login-page">
      <div className="login-card">
        {/* The sign-in comes first in the page, so Tab reaches the username and Sign in before the carousel's
            controls (#1127, WCAG 2.4.3). The panel is still drawn on the left: `order: -1` in login.css. */}
        <section className="login-left">
          <div className="login-brand">
            <picture>
              <source media="(prefers-color-scheme: light)" srcSet={wordmarkLight.src} />
              <img
                src={wordmarkDark.src}
                alt="BuLLM. Enterprise Workflows. Intelligently Done."
                className="login-lockup"
                width={215}
              />
            </picture>
          </div>
          <h1 className="login-title">Welcome back</h1>
          <p className="login-lede">Sign in to your BuLLM workspace.</p>

          {error && (
            <div className="login-alert" role="alert">
              <Alert />
              <span>
                <span>{ERRORS[error] ?? "Sign-in failed. Try again."}</span>
                {reference && <span className="login-ref">Reference: {reference}</span>}
              </span>
            </div>
          )}

          {keycloak && (
            <form
              className="login-form"
              action={keycloakSignIn}
              noValidate
              onSubmit={(e) => {
                if (username.trim()) return;
                e.preventDefault(); // nothing goes to Keycloak
                setMissing(true);
                usernameRef.current?.focus();
              }}
            >
              <input type="hidden" name="portal" value={portal} />
              {callbackUrl && <input type="hidden" name="callbackUrl" value={callbackUrl} />}
              <div className="login-field">
                <label htmlFor="login-username">Username or email</label>
                <input
                  id="login-username"
                  name="username"
                  type="text"
                  autoComplete="username"
                  maxLength={MAX_LOGIN_HINT} // #1158: a paste is cut here; the action refuses more
                  placeholder="you@company.com or username"
                  autoFocus
                  ref={usernameRef}
                  value={username}
                  onChange={(e) => {
                    setUsername(e.target.value);
                    setMissing(false);
                  }}
                  aria-required="true"
                  aria-invalid={missing || undefined}
                  aria-describedby={
                    missing ? "login-username-error login-pw-note" : "login-pw-note"
                  }
                />
                {missing && (
                  <p id="login-username-error" className="login-err" role="alert">
                    <Alert />
                    {USERNAME_REQUIRED}
                  </p>
                )}
                <p id="login-pw-note" className="login-hint">
                  You enter your password on the next secure step.
                </p>
              </div>
              <button type="submit" className="login-submit" aria-label="Sign in with Keycloak">
                Sign in
              </button>
            </form>
          )}

          {/* The role buttons skip Keycloak, so the API rejects them (401): they exist only while Keycloak is off. */}
          {enabled && !keycloak && (
            <div className="login-dev">
              <p className="login-hint">Development sign-in (SBAM_DEV_AUTH=1)</p>
              {dev.map((c) => (
                <form key={c.roles} action={devSignIn}>
                  <input type="hidden" name="roles" value={c.roles} />
                  <button type="submit" className="login-submit">
                    {c.label}
                  </button>
                </form>
              ))}
            </div>
          )}

          {!enabled && !keycloak && (
            <p className="login-hint">Keycloak sign-in is not configured yet.</p>
          )}

          <p className="login-note">
            Access is invite-only. Contact your administrator for an account.
          </p>
          <p className="login-hint">
            <a href={other.href}>{other.label}</a>
          </p>
        </section>
        <Showcase label={panel} />
      </div>
    </main>
  );
}

export const ROTATE_MS = 6000;
const REDUCED_MOTION = "(prefers-reduced-motion: reduce)";

/** The user's reduced-motion setting, followed live (false where matchMedia does not exist). */
function useReducedMotion(): boolean {
  const [reduced, setReduced] = useState(false);
  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const query = window.matchMedia(REDUCED_MOTION);
    const f = () => setReduced(query.matches);
    f();
    query.addEventListener("change", f);
    return () => query.removeEventListener("change", f);
  }, []);
  return reduced;
}

const PauseIcon = () => (
  <svg width="18" height="18" viewBox="0 0 16 16" fill="currentColor" aria-hidden>
    <rect x="4" y="3" width="2.6" height="10" rx="0.8" />
    <rect x="9.4" y="3" width="2.6" height="10" rx="0.8" />
  </svg>
);

const PlayIcon = () => (
  <svg width="18" height="18" viewBox="0 0 16 16" fill="currentColor" aria-hidden>
    <path d="M5 3.2v9.6a.6.6 0 0 0 .9.5l7.4-4.8a.6.6 0 0 0 0-1L5.9 2.7a.6.6 0 0 0-.9.5z" />
  </svg>
);

/**
 * The rotating messages on the login panel. WCAG 2.2.2 (#1119, BUG-02): a Pause/Play button stops the rotation
 * until the user plays it again; the pointer over the panel or focus inside it holds it; with reduced motion it
 * does not rotate on its own (the user can still step through, or press Play). A hidden tab holds it too.
 */
function Showcase({ label }: { label: string }) {
  const n = LOGIN_MESSAGES.length;
  const [i, setI] = useState(0);
  const [prev, setPrev] = useState<number | null>(null);
  const [manual, setManual] = useState(false);
  const [held, setHeld] = useState(false);
  const [hidden, setHidden] = useState(false);
  const [restart, setRestart] = useState(0);
  // The user's own choice (Pause or Play); until there is one, reduced motion decides.
  const [choice, setChoice] = useState<"paused" | "playing" | null>(null);
  const reduced = useReducedMotion();
  const paused = choice === null ? reduced : choice === "paused";
  const cur = useRef(0);

  const show = (to: number, byUser: boolean) => {
    const next = ((to % n) + n) % n;
    if (next === cur.current) return;
    setPrev(cur.current);
    cur.current = next;
    setI(next);
    setManual(byUser);
    if (byUser) setRestart((r) => r + 1);
  };

  useEffect(() => {
    const f = () => setHidden(document.hidden);
    f();
    document.addEventListener("visibilitychange", f);
    return () => document.removeEventListener("visibilitychange", f);
  }, []);
  useEffect(() => {
    if (paused || held || hidden || n < 2) return;
    const t = setInterval(() => show(cur.current + 1, false), ROTATE_MS);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [paused, held, hidden, n, restart]);

  const m = LOGIN_MESSAGES[i]!;
  const old = prev !== null ? LOGIN_MESSAGES[prev] : null;
  return (
    <aside
      className="login-panel"
      aria-label={label}
      onMouseEnter={() => setHeld(true)}
      onMouseLeave={() => setHeld(false)}
      onFocus={() => setHeld(true)}
      onBlur={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setHeld(false);
      }}
    >
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img src={panel.src} alt="" className="login-panel-art" width={580} height={440} />
      <div className="login-panel-body">
        <ul className="login-chips" aria-label="Product areas">
          <li>Four stages</li>
          <li>FDE Workbench</li>
          <li>Sandbox</li>
        </ul>
        <div className="login-rotator">
          <div className="login-quote" aria-live={manual ? "polite" : "off"}>
            {old && (
              <div
                key={`o${prev}`}
                className="login-quote-text out"
                aria-hidden
                onAnimationEnd={() => setPrev(null)}
              >
                <p className="login-quote-head">{old.headline}</p>
                <p className="login-quote-flow">{old.flow}</p>
              </div>
            )}
            <div key={i} className="login-quote-text in">
              <p className="login-quote-head">{m.headline}</p>
              <p className="login-quote-flow">{m.flow}</p>
            </div>
          </div>
          <div className="login-controls">
            <div className="login-dots">
              {LOGIN_MESSAGES.map((_, k) => (
                <button
                  key={k}
                  type="button"
                  className="login-dot"
                  aria-label={`Show message ${k + 1} of ${n}`}
                  aria-current={k === i ? "true" : undefined}
                  onClick={() => show(k, true)}
                />
              ))}
            </div>
            <div className="login-arrows">
              <button
                type="button"
                className="login-arrow"
                aria-label={paused ? "Play messages" : "Pause messages"}
                onClick={() => setChoice(paused ? "playing" : "paused")}
              >
                {paused ? <PlayIcon /> : <PauseIcon />}
              </button>
              <button
                type="button"
                className="login-arrow"
                aria-label="Previous message"
                onClick={() => show(cur.current - 1, true)}
              >
                <Arrow dir="left" />
              </button>
              <button
                type="button"
                className="login-arrow"
                aria-label="Next message"
                onClick={() => show(cur.current + 1, true)}
              >
                <Arrow dir="right" />
              </button>
            </div>
          </div>
        </div>
      </div>
    </aside>
  );
}
