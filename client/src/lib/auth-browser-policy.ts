/** App URLs select resources, never carry authentication authority. */
export const isProtectedPage = (path: string): boolean =>
  /^\/(admin(?:\/|$)|projects(?:\/|$)|registry(?:\/|$)|$)/.test(path);

export const isPrivateResponse = (path: string): boolean =>
  isProtectedPage(path) ||
  /^\/(?:login(?:-|\/|$)|(?:accept-invitation|accept-membership|workspace)(?:\/|$)|api\/(?:auth|proxy)(?:\/|$))/.test(
    path,
  );

/** HTTP caching and browser history are separate; restored documents also need revalidation. */
export function privateResponse<T extends Response>(response: T): T {
  const set = (target: Response) => {
    target.headers.set("Cache-Control", "private, no-store, max-age=0, must-revalidate");
    target.headers.set("Pragma", "no-cache");
    target.headers.set("Expires", "0");
    // same-origin, not no-referrer: no URL ever leaves the site, but a same-origin POST (the sign-in form action) still carries
    // its Origin. `no-referrer` makes browsers send `Origin: null`, which Next rejects as an invalid Server Action (blank /login).
    target.headers.set("Referrer-Policy", "same-origin");
    return target;
  };
  try {
    return set(response) as T;
  } catch (error) {
    // `Response.redirect()` / `Response.error()` have IMMUTABLE headers (Auth.js answers its callback errors with
    // one: "TypeError: immutable" in renderToResponse). Copy into a mutable Response and set the headers there.
    if (!(error instanceof TypeError)) throw error;
    const copy = new Response(response.body, {
      status: response.status,
      statusText: response.statusText,
      headers: new Headers(response.headers),
    });
    return set(copy) as T;
  }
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
