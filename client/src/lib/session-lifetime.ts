// #795 item 12: the Auth.js session lives as long as Keycloak's SSO session, not Auth.js's default of
// 30 days. compose/keycloak/realm-bullm.json sets ssoSessionIdleTimeout and ssoSessionMaxLifespan;
// session-lifetime.test.ts fails if these drift from it (the client image cannot read the realm file).
//   idle: session.maxAge. Every /api/proxy call runs Auth.js `auth()`, which re-issues the JWT cookie
//         with a new expiry, so a session idle this long is gone, as Keycloak's is.
//   max:  `pastMaxLifespan` on the sign-in time: refresh would fail at Keycloak then anyway; this ends
//         the session at the same moment without a round trip.
export const SSO_IDLE_SECONDS = 1800;
export const SSO_MAX_SECONDS = 43200; // 12 h: the FDE ceiling; BAM enforces each role's stricter limit server-side

/** True once the session is older than Keycloak's SSO max lifespan. */
export const pastMaxLifespan = (signedInAt: number | undefined, now: number): boolean =>
  signedInAt !== undefined && now - signedInAt >= SSO_MAX_SECONDS;
