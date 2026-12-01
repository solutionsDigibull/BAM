import { devSignIn } from "../actions";
import { PORTALS, type LoginPortal } from "./portals";

/** The role buttons skip Keycloak, so the API rejects them (401): they exist only while Keycloak is off. */
export function DevSignIn({ portal }: { portal: LoginPortal }) {
  return (
    <div className="login-dev">
      <p className="login-hint">Development sign-in (SBAM_DEV_AUTH=1)</p>
      {PORTALS[portal].dev.map((c) => (
        <form key={c.roles} action={devSignIn}>
          <input type="hidden" name="roles" value={c.roles} />
          <button type="submit" className="login-submit">
            {c.label}
          </button>
        </form>
      ))}
    </div>
  );
}
