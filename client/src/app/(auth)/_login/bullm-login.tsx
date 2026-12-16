import type { ReactNode } from "react";

import wordmarkDark from "./assets/bullm-wordmark-dark.png";
import wordmarkLight from "./assets/bullm-wordmark-light.png";
import { DevSignIn } from "./dev-signin";
import { Alert } from "./icons";
import { KeycloakForm } from "./keycloak-form";
import { ERRORS, PORTALS, type LoginPortal } from "./portals";
import { Showcase } from "./showcase";
import "./login.css";

export { ROTATE_MS } from "./showcase";

/**
 * The login card's frame: brand, card and showcase. The sign-in form and the workspace picker (the step after
 * Keycloak returns) both sit in it, so choosing a tenant is part of the same card, not a separate page.
 */
export function LoginFrame({ panel, children }: { panel: string; children: ReactNode }) {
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
                width={946}
                height={291}
              />
            </picture>
          </div>
          {children}
        </section>
        <Showcase label={panel} />
      </div>
    </main>
  );
}

/**
 * The Admin and FDE sign-in, in the BuLLM look (#719, #785). The password is never typed here: "Sign in" goes to Keycloak, which asks for
 * it on its own page. A username or email typed here travels to Keycloak as a hint, so its form arrives filled in.
 * Keycloak accepts either, so its format is not checked here; it must not be empty (#1109): an empty field shows
 * an inline error and nothing is sent.
 */
export function BullmLogin({
  portal,
  neutral = false,
  enabled,
  keycloak = false,
  error,
  reference,
  callbackUrl,
}: {
  portal: LoginPortal;
  /** The single customer login (M8): no cross-link to "the other portal". */
  neutral?: boolean;
  /** Development sign-in (SBAM_DEV_AUTH=1): the role buttons stay for local work without Keycloak. */
  enabled: boolean;
  keycloak?: boolean;
  error?: string;
  reference?: string;
  callbackUrl?: string;
}) {
  const { other, panel } = PORTALS[portal];

  return (
    <LoginFrame panel={panel}>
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

      {keycloak && <KeycloakForm portal={portal} callbackUrl={callbackUrl} />}
      {enabled && !keycloak && <DevSignIn portal={portal} />}
      {!enabled && !keycloak && (
        <p className="login-hint">Keycloak sign-in is not configured yet.</p>
      )}

      <p className="login-note">
        Access is invite-only. Contact your administrator for an account.
      </p>
      {!neutral && (
        <p className="login-hint">
          <a href={other.href}>{other.label}</a>
        </p>
      )}
    </LoginFrame>
  );
}
