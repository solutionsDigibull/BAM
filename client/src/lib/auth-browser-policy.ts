/** App URLs select resources, never carry authentication authority. */
export const isProtectedPage = (path: string): boolean =>
  /^\/(admin(?:\/|$)|projects(?:\/|$)|registry(?:\/|$)|$)/.test(path);

export const isPrivateResponse = (path: string): boolean =>
  isProtectedPage(path) || /^\/(?:login(?:-|\/|$)|api\/(?:auth|proxy)(?:\/|$))/.test(path);

/** HTTP caching and browser history are separate; restored documents also need revalidation. */
export function privateResponse<T extends Response>(response: T): T {
  response.headers.set("Cache-Control", "private, no-store, max-age=0, must-revalidate");
  response.headers.set("Pragma", "no-cache");
  response.headers.set("Expires", "0");
  response.headers.set("Referrer-Policy", "no-referrer");
  return response;
}

/**
 * A redirect whose headers can still be set. `Response.redirect()` returns a Response with IMMUTABLE headers, so
 * `privateResponse(Response.redirect(...))` threw "TypeError: immutable" (the stale-cookie 500 on /api/session/end).
 */
export function redirectTo(url: URL | string, status: 301 | 302 | 303 | 307 | 308 = 303): Response {
  return new Response(null, { status, headers: { location: String(url) } });
}

/** Do not retain OAuth artefacts as a post-login resource destination. */
export function resourceDestination(path: string, search: string): string {
  const params = new URLSearchParams(search);
  for (const key of [...params.keys()]) {
    if (
      ["access_token", "refresh_token", "id_token", "code", "state", "session_state"].includes(
        key.toLowerCase(),
      )
    )
      params.delete(key);
  }
  const query = params.toString();
  return path + (query ? `?${query}` : "");
}
