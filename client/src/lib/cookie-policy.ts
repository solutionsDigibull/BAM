/** Auth cookies are Secure exactly when the site is https; a deployed (https) profile can never get them without. */
export const secureCookies = (authUrl: string | undefined): boolean =>
  (authUrl ?? "").startsWith("https://");

/** Deployed profile guard: an https AUTH_URL is mandatory when SBAM_DEPLOYED=1 (fail closed at startup). */
export function assertSecureWhenDeployed(env: Record<string, string | undefined>): void {
  if (env.SBAM_DEPLOYED === "1" && !secureCookies(env.AUTH_URL)) {
    throw new Error("AUTH_URL must be https in a deployed environment (Secure session cookies)");
  }
}
