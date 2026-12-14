/**
 * Tell sbam-api that this session signed out (A-32, #458), so a copy of its access token stops
 * working now and not when the token expires. Best effort and short: signing out must never hang
 * or fail because the API is slow or down, and the Keycloak end-session redirect follows either way.
 */
export const LOGOUT_TIMEOUT_MS = 3000;

export async function revokeApiSession(
  accessToken: string | undefined,
  apiUrl: string,
  post: typeof fetch = fetch,
  everywhere = false,
): Promise<boolean> {
  if (!accessToken) return false;
  try {
    // `everywhere`: every session of this account, on every device, not just this one (M6).
    const response = await post(`${apiUrl}/api/v1/auth/${everywhere ? "logout-all" : "logout"}`, {
      method: "POST",
      headers: { authorization: `Bearer ${accessToken}` },
      signal: AbortSignal.timeout(LOGOUT_TIMEOUT_MS),
    });
    return response.ok;
  } catch {
    return false;
  }
}
