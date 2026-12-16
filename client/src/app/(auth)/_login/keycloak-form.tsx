"use client";

import { useRef, useState, type FormEvent } from "react";

import { MAX_LOGIN_HINT } from "@/lib/login-hint";

import { keycloakSignIn } from "../actions";
import { Alert } from "./icons";
import { USERNAME_REQUIRED, usernameCutOff, type LoginPortal } from "./portals";

/**
 * "Sign in" goes to Keycloak, which asks for the password on its own page; a username or email typed here travels
 * as a hint. Its format is not checked (Keycloak accepts either); it must not be empty (#1109): an empty field shows
 * an inline error, takes focus, and nothing is sent.
 */
export function KeycloakForm({
  portal,
  callbackUrl,
}: {
  portal: LoginPortal;
  callbackUrl?: string;
}) {
  // The mode is an authentication CONTEXT, not a privilege: it picks which Keycloak client the sign-in starts
  // with, and the server then admits only an account authorised for that workspace (no auto-continue).
  const [mode, setMode] = useState<LoginPortal>(portal);
  const [username, setUsername] = useState("");
  const [missing, setMissing] = useState(false);
  // DIG-10: the field's maxlength drops whatever goes past it without a word; say so instead.
  const [cutOff, setCutOff] = useState(false);
  const usernameRef = useRef<HTMLInputElement>(null);

  /** Would adding `added` characters (in place of the selection) go past the cap? */
  const overflows = (field: HTMLInputElement, added: number) =>
    field.value.length - ((field.selectionEnd ?? 0) - (field.selectionStart ?? 0)) + added >
    MAX_LOGIN_HINT;

  const refuseBlank = (e: FormEvent<HTMLFormElement>) => {
    if (username.trim()) return;
    e.preventDefault(); // nothing goes to Keycloak
    setMissing(true);
    usernameRef.current?.focus();
  };

  return (
    <form className="login-form" action={keycloakSignIn} noValidate onSubmit={refuseBlank}>
      <input type="hidden" name="portal" value={mode} />
      <div className="login-field">
        <span id="login-mode-label" className="login-mode-label">
          Sign in as
        </span>
        <div role="radiogroup" aria-labelledby="login-mode-label" className="login-mode">
          {(["admin", "fde"] as const).map((value) => (
            <label key={value} className="login-mode-option" data-selected={mode === value}>
              <input
                type="radio"
                name="login-mode"
                value={value}
                checked={mode === value}
                onChange={() => setMode(value)}
              />
              {value === "admin" ? "Admin" : "FDE"}
            </label>
          ))}
        </div>
      </div>
      {callbackUrl && <input type="hidden" name="callbackUrl" value={callbackUrl} />}
      <div className="login-field">
        <label htmlFor="login-username">Username or email</label>
        <input
          id="login-username"
          name="username"
          type="text"
          required
          autoComplete="username"
          autoCapitalize="none"
          autoCorrect="off"
          spellCheck={false}
          enterKeyHint="go"
          maxLength={MAX_LOGIN_HINT} // #1158: a paste is cut here; the action refuses more
          placeholder="you@company.com or username"
          autoFocus
          ref={usernameRef}
          value={username}
          onChange={(e) => {
            setUsername(e.target.value);
            setMissing(false);
            if (e.target.value.length < MAX_LOGIN_HINT) setCutOff(false);
          }}
          onPaste={(e) => {
            if (overflows(e.currentTarget, e.clipboardData.getData("text").length)) setCutOff(true);
          }}
          onKeyDown={(e) => {
            const typed = e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey;
            if (typed && overflows(e.currentTarget, 1)) setCutOff(true);
          }}
          aria-required="true"
          aria-invalid={missing || undefined}
          aria-describedby={
            [missing && "login-username-error", cutOff && "login-username-cut", "login-pw-note"]
              .filter(Boolean)
              .join(" ") || undefined
          }
        />
        {missing && (
          <p id="login-username-error" className="login-err" role="alert">
            <Alert />
            {USERNAME_REQUIRED}
          </p>
        )}
        {cutOff && (
          <p id="login-username-cut" className="login-err" role="alert">
            <Alert />
            {usernameCutOff(MAX_LOGIN_HINT)}
          </p>
        )}
        <p id="login-pw-note" className="login-hint">
          You enter your password on the next secure step.
        </p>
      </div>
      <button type="submit" className="login-submit">
        Sign in
      </button>
    </form>
  );
}
