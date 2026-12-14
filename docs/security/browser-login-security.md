# Browser login, history and logout security

Local security milestone. It does not activate a deployment or finish the durable-session
architecture. Existing customer clients, mandatory Keycloak factors, signed API verification,
tenant/role checks and PKCE/state/nonce are retained. No credential is collected by BAM.

## User-visible guarantees and boundaries

- Copying an application resource URL into an independent browser profile/context transfers
  no cookie or authentication authority. Without that browser's own valid session, protected
  navigation redirects before rendering and the API proxy returns 401. An already signed-in
  second browser keeps its own authority; its access still needs server authorization.
- URL query values cannot create an application session. Access/refresh/ID tokens, authorization
  code/state/session_state are removed from retained post-login resource destinations. OIDC
  callbacks themselves still use the library's provider-bound state, nonce and PKCE checks;
  copied callback URLs are not bearer-login links. Invitation acceptance links remain separate
  intentional one-use credentials, not authenticated sessions.
- Explicit sign-in and portal switching request `prompt=login,max_age=0`. This prevents the
  application from deliberately choosing silent SSO after the user requests a login. It is
  not proof of fresh factor execution: pinned Keycloak/browser signed-auth_time acceptance
  remains necessary. No WebAuthn/passkey or factor downgrade is introduced here.
- Missing, nonfinite, future or absolute-expired app sign-in anchors are refused in both page
  session reads and Auth.js refresh callbacks. Existing cookies lacking the anchor require
  reauthentication. These are the existing realm-compatible lifetimes, not the future
  role-specific authoritative idle/session policy.
- Logout clears the local Auth.js cookie even with no IdP hint or decoding failure. A usable
  access token is submitted for API revocation even if the ID-token hint is missing. Local
  clearance precedes remote work; RP-initiated Keycloak logout remains. Remote API revocation
  is still best effort in the existing implementation: network loss is not a durable logout
  receipt, and a copied old bearer token may need the later authoritative session gate.
- Protected documents, login/auth responses and API proxy responses receive private no-store,
  no-cache and no-referrer headers, including redirects and errors. Server-side fetch no-store
  alone did not ensure browser responses were noncacheable. Upstream public cache directives
  cannot override this boundary; Auth.js Set-Cookie responses are retained. Prefetch headers no longer opt protected requests out of the framework proxy matcher; authentication and response privacy apply before their payload is rendered too.
- A pagehide handler hides protected document content before history freezing. A restored
  persisted pageshow keeps it hidden and performs a full reload through server guards, dropping
  frozen router/query state. Router popstate is also intercepted in capture phase: Back/Forward (including hash/query history) uses a full request instead of trusting the Router Cache. This intentionally trades SPA history speed for revalidation. Cleanup does not unhide stale content once revalidation begins. A 401 uses history replacement, hides stale content and stops
  polling. This is a UI privacy defense, not a browser authentication authority. HTTP no-store
  alone is not a universal bfcache prohibition. No unload handler or fake JS human-idle signal
  is used. Browser extensions/screenshots/OS snapshots are outside these guarantees.
- Cookie-authenticated API writes compare the complete configured public origin, including
  scheme. Local container development can use host+request-scheme fallback when AUTH_URL is
  absent. Production must pin AUTH_URL and trusted reverse-proxy forwarding; host-header
  configuration is a deployment prerequisite, not a caller-controlled authority.

No broad Clear-Site-Data storage deletion is added in this change: it could erase unsaved
private drafts across the origin, and prefix-domain cookie clearing can affect sibling apps.
The application cookie is cleared through Auth.js; private-draft retention/removal and
cross-tab all-device revocation need their reviewed lifecycle. No unsupported claim that a
few client event handlers revoke a stolen cookie or stop an old provider side effect is made.

## Verification

Focused tests cover copied-resource URLs with separate session observations, wrong portal,
post-logout redirect, no-store response/cookie preservation, disabled session exposure of
access/ID/refresh tokens, active login parameters, bad lifetime anchors, callback hygiene,
pagehide/persisted pageshow handling, cleared cookies on missing/failed IdP hints and
scheme-downgrade CSRF rejection. Existing refresh rotation, callback and login-input tests
remain. Real installed Auth.js core callback tests use synthetic discovery and prove missing initiating-browser check cookies produce InvalidCheck before a token exchange; no session is created. They do not emulate a complete successful IdP ceremony. Strict client typing, ESLint and formatting are required.

A bounded real Chromium loopback fixture exercises independent cookie jars and the actual
lifecycle helper after cookie clearance, including actual pushState/Back navigation. Its persisted event is explicitly injected; this
is not natural-bfcache eligibility, product-session or Keycloak acceptance. No real accounts,
credentials, product server, Docker or production data are used by that fixture.

Required real product acceptance before rollout:

1. Sign in with mandatory FDE/admin factors; copy project URL and OAuth callback into an
   independent browser profile. Resource requires independent login; replayed callback fails
   state/PKCE/provider binding and never creates a session or switches accounts silently.
2. Log out, use Back/Forward/refresh/Undo/closed-tab restore in each supported browser. No
   private payload or API access returns; ordinary login requires the configured active
   ceremony. Verify natural bfcache, suspended tabs and offline restoration independently.
3. Validate logout/API and IdP outages, copied bearer tokens, restored cookies, expiration,
   two tabs/devices, cross-tenant/role changes, CSRF and exact callback origin. Resolve
   remote revocation uncertainty through the future durable security transaction/outbox.
4. Couple authoritative enrollment/tombstones, API and refresh with current grants and
   externally fenced recovery. Prove idle expiry cannot be extended by polling/refresh or
   cookie reset; warnings and step-up cannot reset absolute lifetime.
5. Review HTTPS/host-only HttpOnly/SameSite cookie attributes on the actual deployed origin,
   CSP/edge/cache behavior, real Keycloak client configuration and current patched dependency
   versions. This milestone changes neither infrastructure nor library versions.

Sources: [browser history restoration](https://web.dev/articles/bfcache),
[Chrome no-store and bfcache](https://developer.chrome.com/docs/web-platform/bfcache-ccns),
[Auth.js OIDC checks](https://authjs.dev/reference/core/providers), and the installed
next-auth5.0.0-beta.32 source. The official provider-check advisory lists beta.32 as patched;
no version bump or exploit claim is inferred from this audit.
