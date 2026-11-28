"use client";

import { useRef, useState, type FormEvent } from "react";

import { MAX_LOGIN_HINT } from "@/lib/login-hint";

import { keycloakSignIn } from "../actions";
import { Alert } from "./icons";
import { USERNAME_REQUIRED, type LoginPortal } from "./portals";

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
  const [username, setUsername] = useState("");
  const [missing, setMissing] = useState(false);
  const usernameRef = useRef<HTMLInputElement>(null);

  const refuseBlank = (e: FormEvent<HTMLFormElement>) => {
    if (username.trim()) return;
    e.preventDefault(); // nothing goes to Keycloak
    setMissing(true);
    usernameRef.current?.focus();
  };

  return (
    <form className="login-form" action={keycloakSignIn} noValidate onSubmit={refuseBlank}>
      <input type="hidden" name="portal" value={portal} />
      {callbackUrl && <input type="hidden" name="callbackUrl" value={callbackUrl} />}
      <div className="login-field">
        <label htmlFor="login-username">Username or email</label>
        <input
          id="login-username"
          name="username"
          type="text"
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
          }}
          aria-required="true"
          aria-invalid={missing || undefined}
          aria-describedby={missing ? "login-username-error login-pw-note" : "login-pw-note"}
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
  );
}
