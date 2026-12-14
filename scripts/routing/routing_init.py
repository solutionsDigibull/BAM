"""One-shot initialisation of the ROUTED compose stack (compose/compose.routing.yaml, `PROFILES=routing`).

Runs inside the existing sbam-api image against the EXISTING compose Postgres, after `api-migrate`. Idempotent
(a marker in the routing volume skips a finished run; nothing is dropped or re-created). It:
  0. as the cluster superuser, lets the compose owner LOGIN create the per-tenant principal roles (ALTER ROLE ... CREATEROLE);
  1. installs the routing substrate and enrols the per-tenant READ/COMMAND/PRIVATE/JOB principals
     (`scripts/e2e/provision_routing.py --in-place`, the same code the focused authority stack uses);
  2. writes the recovery lease and the approval OTP key into the volume;
  3. with `--seed-dev-users` (development only): mirrors the seeded Keycloak users into `sbam.users` (id = sub) and names each
     tenant's Keycloak organization, through the sbam-api-admin service account.
Secrets never leave the volume (0600) or the environment; nothing is printed except non-secret counts.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import subprocess
import sys
import urllib.parse
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg

# The dev-seed tenants and users (compose/keycloak/seed.sh); only used with --seed-dev-users.
TENANTS = ("6a1f3e2c-0b7d-4c55-9a51-1c2f0a7e4b11", "8d2b9c4e-5f60-4a18-b3c7-2e9d4f1a6c22")
USERS = (  # (tenant index, username, portal roles)
    (0, "admin-a", ["sbam-admin"]),
    (0, "fde-a1", ["sbam-fde"]),
    (0, "fde-a2", ["sbam-fde"]),
    (0, "fde-ab", ["sbam-fde"]),
    (1, "admin-b", ["sbam-admin"]),
    (1, "fde-b1", ["sbam-fde"]),
)
# Extra tenant memberships of an existing account: a second `users` row with its OWN id and the same keycloak_sub, exactly
# what the membership-accept routine creates (users.id equals the sub only for the first tenant).
EXTRA_MEMBERSHIPS = ((1, "fde-ab", ["sbam-fde"]),)


def _json(url: str, token: str | None = None, data: dict[str, str] | None = None) -> object:
    body = urllib.parse.urlencode(data).encode() if data else None
    req = urllib.request.Request(url, data=body)  # noqa: S310 (fixed internal URL)
    if token:
        req.add_header("authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=20) as res:  # noqa: S310
        return json.load(res)


def seed_dev_users(kc: str, secret: str, dsn: str, tenants: tuple[str, ...]) -> None:
    token = _json(
        f"{kc}/protocol/openid-connect/token",
        data={"grant_type": "client_credentials", "client_id": "sbam-api-admin", "client_secret": secret},
    )["access_token"]  # type: ignore[index]
    admin = kc.replace("/realms/", "/admin/realms/")
    orgs = {o["alias"]: o["id"] for o in _json(f"{admin}/organizations?max=1000", token)}  # type: ignore[union-attr]
    with psycopg.connect(dsn, autocommit=True) as conn:
        for tenant in tenants:
            if tenant in orgs:
                conn.execute("UPDATE sbam.tenants SET keycloak_org_id=%s WHERE id=%s", (orgs[tenant], tenant))
        for index, username, roles in USERS:
            found = _json(f"{admin}/users?username={username}&exact=true", token)
            if not found:
                continue
            sub = found[0]["id"]  # type: ignore[index]
            conn.execute(
                "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,email,portal_roles,status,row_version) "
                "VALUES(%s,%s,%s,%s,%s,'ACTIVE',1) ON CONFLICT DO NOTHING",
                (sub, tenants[index], sub, f"{username}@sbam.test", roles),
            )
        for index, username, roles in EXTRA_MEMBERSHIPS:
            found = _json(f"{admin}/users?username={username}&exact=true", token)
            if not found:
                continue
            sub = found[0]["id"]  # type: ignore[index]
            exists = conn.execute(
                "SELECT 1 FROM sbam.users WHERE tenant_id=%s AND keycloak_sub=%s", (tenants[index], sub)
            ).fetchone()
            if not exists:
                conn.execute(
                    "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,email,portal_roles,status,row_version) "
                    "VALUES(gen_random_uuid(),%s,%s,%s,%s,'ACTIVE',1)",
                    (tenants[index], sub, f"{username}@sbam.test", roles),
                )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="/run/routing")
    ap.add_argument("--host", default="postgres")
    ap.add_argument("--port", type=int, default=5432)
    ap.add_argument("--db", default="sbam")
    ap.add_argument("--owner", default="sbam")
    ap.add_argument("--issuer", required=True, help="the token issuer as tokens carry it (browser-facing URL, ADR 0002)")
    ap.add_argument("--keycloak-url", required=True, help="the realm URL reachable from this container (admin API)")
    ap.add_argument("--deployment-id", default="local")
    ap.add_argument("--seed-dev-users", action="store_true")
    args = ap.parse_args()
    out = Path(args.out)
    marker = out / ".initialised"
    password = os.environ["SBAM_DB_PASSWORD"]  # the compose owner LOGIN's password (never printed)
    dsn = f"postgresql://{args.owner}:{password}@{args.host}:{args.port}/{args.db}"
    tenants = tuple(
        t for t in os.environ.get("ROUTING_TENANTS", ",".join(TENANTS)).split(",") if t.strip()
    )
    if not marker.exists():
        # Least privilege, one explicit step: only the cluster superuser (the same login db-roles uses) may let the
        # compose OWNER login mint the per-tenant principal roles. Nothing else is granted to it here.
        with psycopg.connect(
            f"postgresql://postgres:{os.environ['POSTGRES_PASSWORD']}@{args.host}:{args.port}/postgres", autocommit=True
        ) as root:
            root.execute(f'ALTER ROLE "{args.owner}" CREATEROLE')
            # PostgreSQL 16: a role's creator gets ADMIN only, not SET/INHERIT, unless told otherwise; the installer
            # must SET ROLE to the roles it creates (and to the guard owner this step creates).
            root.execute(f"ALTER ROLE \"{args.owner}\" SET createrole_self_grant = 'set, inherit'")
            if not root.execute("SELECT 1 FROM pg_roles WHERE rolname='bam_guard_owner'").fetchone():
                root.execute("CREATE ROLE bam_guard_owner NOLOGIN NOSUPERUSER NOBYPASSRLS")
            root.execute(f'GRANT bam_guard_owner TO "{args.owner}" WITH SET TRUE, INHERIT TRUE')
            # The platform routine owner needs BYPASSRLS, which only a BYPASSRLS creator may grant: create it here with
            # exactly the reviewed attributes (install_platform_interface accepts it and refuses any other shape).
            from sbam_api.db.platform_sql import OWNER as platform_owner

            if not root.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (platform_owner,)).fetchone():
                root.execute(
                    f'CREATE ROLE "{platform_owner}" NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE BYPASSRLS'
                )
            root.execute(f'GRANT "{platform_owner}" TO "{args.owner}" WITH SET TRUE, INHERIT TRUE')
        here = Path(__file__).resolve().parent.parent / "e2e" / "provision_routing.py"
        subprocess.run(  # noqa: S603
            [sys.executable, str(here), "--in-place", "--host", args.host, "--port", str(args.port), "--db", args.db,
             "--owner", args.owner, "--password", password, "--issuer", args.issuer, "--out", str(out),
             "--tenants", ",".join(tenants)],
            check=True,
        )
        keys = out / "approval-keys"
        keys.mkdir(mode=0o700, exist_ok=True)
        key = keys / "otp_hmac_key"
        if not key.exists():
            fd = os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as handle:
                handle.write(secrets.token_hex(32))
        lease = out / "recovery-lease.json"
        # generation/deployment_id must match the runtime stamp; the provisioning authority replaces this in a hosted
        # deployment (ops/hosting recovery publisher), this local file lease is the development source only.
        body = {"deployment_id": args.deployment_id, "generation": 1,
                "valid_until": (datetime.now(UTC) + timedelta(days=30)).isoformat()}
        fd = os.open(lease, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as handle:
            json.dump(body, handle)
    if args.seed_dev_users:
        # Development data only: the seeded users are mirrored as the cluster superuser (the RLS-confined owner cannot
        # write them, by design); a real deployment creates users through invitations/provisioning, never this path.
        super_dsn = f"postgresql://postgres:{os.environ['POSTGRES_PASSWORD']}@{args.host}:{args.port}/{args.db}"
        seed_dev_users(args.keycloak_url, os.environ["KEYCLOAK_ADMIN_CLIENT_SECRET"], super_dsn, tenants)
    marker.write_text("ok\n")
    print(f"routing init complete: {len(tenants)} tenants")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
