#!/usr/bin/env python
"""Provision a disposable scratch database for the ROUTING-ON real stack.

Builds, on an owned PostgreSQL, the full fixed-LOGIN routing substrate that the production API uses
when DB_ROUTING=on: the guard registry + restrictive RLS barriers, the central authority
(`bam_auth`), the platform interface (`bam_platform`/job login) and operator authority, one set of
restricted LOGIN principals per tenant and purpose (READ/COMMAND/PRIVATE), the registered Keycloak
issuer, and the trusted `routing.json` (bindings + 0600 secret files) the API reads.

Run with the server package on PYTHONPATH and `uv run --offline`. Owned/disposable targets only.
"""

from __future__ import annotations

import argparse
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
from alembic import command
from sbam_api.db.migrate import config as alembic_config
from sbam_api.db.session import make_engine
from sbam_api.tenancy.principal_security_sql import install_registry
from sbam_api.tenancy.principal_sessions import PrincipalPurpose
from sbam_api.tenancy.provisioning import (
    install_account_authority,
    install_admission_capture,
    install_barriers,
    install_central_authority,
    install_credential_c0,
    install_invitation_accept,
    install_joined_command_interface,
    install_private_authority,
    install_membership_accept,
    install_operator_authority,
    install_platform_admin_authority,
    install_platform_interface,
    install_provisioning_mirror,
    provision_principal,
    revoke_legacy_runtime,
    write_local_routing,
)
from sqlalchemy import text
from sqlalchemy.engine import make_url


def admin_dsn(host: str, port: int, password: str, database: str, owner: str = "harness_owner") -> str:
    return f"postgresql://{owner}:{password}@{host}:{port}/{database}"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=15432)
    ap.add_argument("--password", default="ownerpw")
    ap.add_argument("--db", default="routing_ws")
    ap.add_argument("--issuer", required=True)
    ap.add_argument("--out", default="/tmp/bam-routing")
    ap.add_argument("--owner", default="harness_owner", help="owner LOGIN that installs the routines")
    ap.add_argument(
        "--in-place",
        action="store_true",
        help="install into the EXISTING migrated database (compose): never drops or creates a database or runs "
        "alembic (api-migrate already did); the cluster-global guard owner is created only if missing",
    )
    ap.add_argument("--tenants", required=True, help="comma-separated tenant UUIDs")
    args = ap.parse_args()

    tenants = [uuid.UUID(t.strip()) for t in args.tenants.split(",") if t.strip()]
    pw = args.password
    root_dsn = admin_dsn(args.host, args.port, pw, "postgres", args.owner)

    if args.in_place:
        with psycopg.connect(root_dsn, autocommit=True) as root:
            if not root.execute("SELECT 1 FROM pg_roles WHERE rolname='bam_guard_owner'").fetchone():
                root.execute("CREATE ROLE bam_guard_owner NOLOGIN NOSUPERUSER NOBYPASSRLS")
    else:
        # Fresh scratch database and the pre-created NOLOGIN guard owner (cluster-global).
        with psycopg.connect(root_dsn, autocommit=True) as root:
            root.execute(f'DROP DATABASE IF EXISTS "{args.db}" WITH (FORCE)')
            root.execute(f'CREATE DATABASE "{args.db}"')
            for role in ("bam_guard_owner",):
                root.execute(f'DROP ROLE IF EXISTS "{role}"')
            root.execute("CREATE ROLE bam_guard_owner NOLOGIN NOSUPERUSER NOBYPASSRLS")

    db_dsn = admin_dsn(args.host, args.port, pw, args.db, args.owner)
    sa_url = make_url(db_dsn).set(drivername="postgresql+psycopg").render_as_string(
        hide_password=False
    )

    if not args.in_place:  # in place, api-migrate has already brought the schema to head
        cfg = alembic_config()
        cfg.set_main_option("sqlalchemy.url", sa_url.replace("%", "%%"))
        command.upgrade(cfg, "head")

    engine = make_engine(sa_url)
    bindings: list[tuple[object, str]] = []
    until = datetime.now(UTC) + timedelta(days=30)  # was 1 day: every binding expired the day after install (20261218)
    with engine.begin() as conn:
        install_registry(conn)
        for i, t in enumerate(tenants):
            conn.execute(
                text(
                    "INSERT INTO sbam.tenants(id,name,status,row_version) "
                    "VALUES(:id,:name,'ACTIVE',1) ON CONFLICT DO NOTHING"
                ),
                {"id": t, "name": f"Tenant {chr(65 + i)}"},
            )
        install_barriers(conn)
        revoke_legacy_runtime(conn)
        install_central_authority(conn)
        install_platform_interface(
            conn,
            job_login="bam_pj_rt",
            password=pw,
            workspace_login="bam_ws_rt",
            workspace_password=pw,
        )
        install_operator_authority(
            conn,
            operator_login="bam_op_rt",
            password=pw,
            session_login="bam_ops_rt",
            session_password=pw,
        )
        install_platform_admin_authority(conn, login="bam_ops_rt")  # super-admin platform writes (filetype import)
        install_account_authority(conn, login="bam_ws_rt")  # no-workspace accounts: the workspace LOGIN admits them
        install_invitation_accept(conn, login="bam_acc_rt", password=pw)
        install_membership_accept(conn, login="bam_ws_rt")  # existing accounts joining another tenant
        if not args.in_place:  # the focused harness (owner is a superuser): direct rows
            # register the Keycloak realm issuer (an operator action in production)
            aud = uuid.uuid4()
            conn.execute(
                text(
                    "INSERT INTO sbam.audit_log(id,actor_id,action,entity_type,correlation_id) "
                    "VALUES(:a,'provision','ISSUER_REGISTERED','issuer','bootstrap')"
                ),
                {"a": aud},
            )
            conn.execute(
                text(
                    "INSERT INTO sbam.identity_issuers(issuer_id,issuer_uri,config_version,"
                    "client_policy_ref,lifecycle,audit_id,created_at,updated_at,row_version) "
                    "VALUES(gen_random_uuid(),:u,1,'default','ACTIVE',:a,now(),now(),1)"
                ),
                {"u": args.issuer, "a": aud},
            )
        for t in tenants:
            for purpose in (
                PrincipalPurpose.READ,
                PrincipalPurpose.COMMAND,
                PrincipalPurpose.PRIVATE,
                PrincipalPurpose.JOB,  # background jobs (provisioning relay, sweeps) run on the tenant's JOB principal
            ):
                binding, password = provision_principal(
                    conn,
                    tenant_id=t,
                    purpose=purpose,
                    generation=1,
                    database=args.db,
                    valid_until=until,
                    operation_id=uuid.uuid4(),
                )
                # scram over TCP needs a real password on the login; align it with the secret file.
                conn.exec_driver_sql(
                    f"ALTER ROLE \"{binding.login}\" PASSWORD '{password}'"
                )
                bindings.append((binding, password))
        # C0 credential check: install the function and grant EXECUTE to the COMMAND runtime group,
        # which now exists (created during principal enrollment). Reviewed allowlist, command only.
        install_credential_c0(conn)
        install_admission_capture(conn)
        install_joined_command_interface(conn)
        install_private_authority(conn)  # PRIVATE purpose: credential proof, capture, lease routine (bam_auth USAGE)
        install_provisioning_mirror(conn)  # bam_auth.apply_provisioning_*: the invitation provisioning leg
    if args.in_place:
        # Production shape: the issuer is registered by the OPERATOR authority's audited routine, never by a direct
        # INSERT as the (RLS-confined) owner. The operator LOGIN exists only after the install transaction committed.
        with psycopg.connect(
            host=args.host, port=args.port, user="bam_op_rt", password=pw, dbname=args.db, autocommit=True
        ) as operator:
            operator.execute(
                "SELECT bam_platform.operator_register_issuer_v1(%s, 'default', 'provision')", (args.issuer,)
            )
    engine.dispose()

    out = Path(args.out)
    path = write_local_routing(
        out,
        bindings,  # type: ignore[arg-type]
        host=args.host,
        port=args.port,
        sslmode="disable",
        lifecycle_dsn=db_dsn,
    )
    # The trusted configs the API reads for its platform LOGINs (workspace selection, operator
    # sessions, invitation accept). Each secret file is 0600 and holds the LOGIN's password.
    for name, login in (("workspace.json", "bam_ws_rt"), ("operator.json", "bam_op_rt"),
                        ("invitation-accept.json", "bam_acc_rt")):
        secret = out / f"{login}-secret"
        secret.write_text(pw)
        secret.chmod(0o600)
        cfg = out / name
        cfg.write_text(json.dumps({"login": login, "secret_file": str(secret), "host": args.host,
                                   "port": args.port, "database": args.db, "sslmode": "disable"}))
        cfg.chmod(0o600)
    # patch sslmode/lifecycle already written; just report
    print(f"routing config: {path}")
    print(f"bindings: {len(bindings)} principals across {len(tenants)} tenants")
    print(f"database: {args.db}  issuer: {args.issuer}")


if __name__ == "__main__":
    main()
