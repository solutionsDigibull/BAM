# Component-bound credential delivery adapter

D02 local adapter only; no real credential client, environment/secret read, role issuance,
new engine, route or broker deployment. Trusted startup binds each component to its own
`ComponentPrincipalIssuer`. Its current grant enumerates exact tenant/login/database/
generation/purpose bindings. It is not constructed from a browser request, tenant SQL
argument or an arbitrary claimed component ID. This module reuses PrincipalBinding and
PrincipalCapability, and defines no authentication/session/actor policy.

Before delivery, validate the server-owned component grant, aware validity interval and
exact binding. Resolve a password-free expected endpoint with explicit port and verify-full
TLS parameters. Pass only that exact endpoint to the injected trusted delivery provider.
After provider blocking, reread the grant and endpoint, reject changes/backward time,
expired/overlong capabilities and wrong purpose/tenant/generation/endpoint/certificate paths.
A capability cannot predate or outlive its delivery grant. Refusal never automatically
retries an uncertain provider call. Provider exceptions are discarded before raising the
sanitized error, including removal of exception-chain context; no raw secret is logged.
The URL with its password is returned only in the existing repr-hidden capability.

Compose the issuer with PrincipalSessions and its shared connection allocation. Issuance
occurs outside SQL before the Session opens; current protected SQL mapping/role/purpose
verification remains mandatory. A read/job component's allowlist cannot issue command or
private credentials merely because its caller requests that binding. An authorized trusted
command/private service still must verify the human actor and join current authority with
business state/audit/outbox in one root transaction. A delivery grant/revision or URL alone
is neither actor authority nor a recovery permit.

The grant source, route source and delivery provider are trusted control-plane dependencies;
a compromised universal custodian can cross tenant/component boundaries and is not contained
by this wrapper. Actual OpenBao/custody/server identity, TLS certificates, ACL-backed service
identity and grant publication/drain are separate hosting/operator integration gates. Stable
binding generations must be retired in SQL and old backends/jobs drained before moves; route
reread alone cannot cancel an already admitted transaction or stop an external call. Role
rotation alone does not disconnect PostgreSQL sessions. This synthetic implementation does
not claim any production credential was issued or that an external stop was acknowledged.
