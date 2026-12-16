// The single customer login (M8). `/login` is neutral: it never asks "which portal are you".
// A `workspace` hint only chooses the first Keycloak client to try (admin vs fde) and can come from
// where the user was going (an /admin URL) or a legacy link; what the account may actually enter is
// decided from the verified token roles after authentication (Auth.js signIn callback), and an
// account that belongs to the other workspace is continued there automatically (/login/continue).
// Pure functions, no I/O.
import { landing, safeCallback, type Portal } from "./landing";
import { loginHint } from "./login-hint";

export const LOGIN_PATH = "/login";

const isWorkspace = (value: unknown): value is Portal => value === "admin" || value === "fde";

/** The workspace hint of a query value; anything else is the default (fde). */
export function workspaceHint(raw: string | string[] | null | undefined): Portal {
  const value = Array.isArray(raw) ? raw[0] : raw;
  return isWorkspace(value) ? value : "fde";
}

/** `/login` with only the parameters that matter, `callbackUrl` re-validated for its workspace. */
export function loginUrl(
  options: { workspace?: Portal; callbackUrl?: string | null; error?: string | null } = {},
): string {
  const params = new URLSearchParams();
  const workspace = options.workspace ?? "fde";
  if (workspace === "admin") params.set("workspace", "admin");
  const callback = safeCallback(options.callbackUrl ?? null, workspace);
  if (callback) params.set("callbackUrl", callback);
  if (options.error) params.set("error", options.error);
  const query = params.toString();
  return query ? `${LOGIN_PATH}?${query}` : LOGIN_PATH;
}

/** A legacy `/login-fde`, `/login-admin` or `/login-admin-masters` request mapped to `/login`. */
export function legacyLoginTarget(
  legacy: "fde" | "admin" | "admin-masters",
  query: { error?: string; callbackUrl?: string },
): string {
  const workspace: Portal = legacy === "fde" ? "fde" : "admin";
  const callbackUrl =
    query.callbackUrl || (legacy === "admin-masters" ? "/admin/masters" : undefined);
  return loginUrl({ workspace, callbackUrl, error: query.error });
}

/** Where an account lands once it is known which workspace its roles allow. */
export const continueTarget = (workspace: Portal): string => landing(workspace, []);

/** The workspace's name as the user knows it. */
export const workspaceLabel = (workspace: Portal): string =>
  workspace === "admin" ? "Admin" : "FDE";

function continuation(path: string, workspace: Portal, hint?: unknown): string {
  const params = new URLSearchParams({ workspace });
  const fit = loginHint(hint);
  if (fit) params.set("login_hint", fit);
  return `${path}?${params.toString()}`;
}

/**
 * Where the sign-in callback sends an account whose roles belong to the other workspace: a short page that says
 * why a second sign-in follows (`/login/continuing`), whose button starts it (`continueRoute`). `hint` is the
 * account the first leg just authenticated; it only pre-fills Keycloak's username field so the second leg asks for
 * the password alone (it carries no authority: Keycloak still authenticates, and anything unfit to be a hint is
 * dropped).
 */
export const continueUrl = (workspace: Portal, hint?: unknown): string =>
  continuation("/login/continuing", workspace, hint);

/** The route that starts the second leg through the other workspace's Keycloak client. */
export const continueRoute = (workspace: Portal, hint?: unknown): string =>
  continuation("/login/continue", workspace, hint);
