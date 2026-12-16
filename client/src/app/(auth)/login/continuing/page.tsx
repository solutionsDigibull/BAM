import { continueRoute, workspaceHint, workspaceLabel } from "@/lib/login-routing";

import "../../_login/login.css";

export const metadata = { title: "Continue sign-in" };

/**
 * The explanation before the second sign-in (AUTH-04/AUTH-08). An account whose roles belong to the other workspace
 * authenticates through one Keycloak client first and is then continued through the other, which may ask for the
 * password again (it does not when Keycloak's session already covers the account and the username hint matches).
 * Without a word of explanation that looks like a failed sign-in; this page says what is happening, and its
 * button starts the continuation. Nothing here carries authority: the workspace and hint are re-validated by
 * `/login/continue`, and Keycloak authenticates.
 */
export default async function ContinuingPage({
  searchParams,
}: {
  searchParams: Promise<{ workspace?: string; login_hint?: string }>;
}) {
  const { workspace, login_hint } = await searchParams;
  const target = workspaceHint(workspace);
  const name = workspaceLabel(target);
  return (
    <main className="login-page">
      <div className="login-card">
        <section className="login-left">
          <h1 className="login-title">One more step</h1>
          <p className="login-lede">
            Your account belongs to the {name} portal, not the one you started from. Continue to
            open it. You may be asked to confirm your password.
          </p>
          <p>
            <a
              className="login-submit"
              style={{ padding: "0 28px", textDecoration: "none" }}
              href={continueRoute(target, login_hint)}
            >
              Continue to the {name} portal
            </a>
          </p>
          <p className="login-note">
            Wrong account? <a href="/login">Back to sign in</a>
          </p>
        </section>
      </div>
    </main>
  );
}
