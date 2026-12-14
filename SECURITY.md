# Security policy

SBAM stores customer documents and tenant data, so a vulnerability can have real impact. Please report
it privately and give us time to fix it before any public disclosure.

## Reporting a vulnerability

Do **not** open a public issue, pull request or discussion for a security problem.

1. Use GitHub private vulnerability reporting: on the repository page, open **Security** and choose
   **Report a vulnerability** (`solutionsDigibull/BAM`).
2. Include what you found, the affected component and version or commit, steps to reproduce, the impact
   you expect (for example cross-tenant data access, privilege escalation, secret exposure), and any
   proof-of-concept. Never include real customer data or live credentials.

> TODO(owner): confirm that private vulnerability reporting is enabled for the repository and add a
> monitored security contact address here. No such address is recorded in this repository, so none is
> listed.

## What to expect

Targets, not guarantees: acknowledgement within 3 working days, an initial assessment within 10 working
days, and a fix or mitigation plan for confirmed issues, prioritised by severity. We will credit
reporters who want credit.

## Scope

In scope: this repository (API, workers, client, Compose stack, deployment scripts, Keycloak realm
configuration and CI workflows). Particularly interesting: tenant isolation (RBAC/IDOR), authentication
and session handling, the central authority SQL layer, secrets handling, the sandbox runner and any
egress control bypass.

Out of scope: findings that need a compromised host or admin account, denial of service by volume,
and vulnerabilities in third-party services we only consume (report those upstream).

## Supported versions

Only the current `dev` branch and the latest deployed release receive security fixes.

## For contributors

- Never commit secrets. `.env` files other than `*.example` are ignored; gitleaks runs in pre-commit and CI.
- Changes to the security perimeter (tenancy, identity, db, auth, core, migrations, `compose/`, `.github/`,
  `scripts/hosting/`, `docs/adr/`) require code-owner review: see [`.github/CODEOWNERS`](.github/CODEOWNERS).
- Security design notes live in [`docs/security/`](docs/security) and the decisions in [`docs/adr/`](docs/adr/README.md).
