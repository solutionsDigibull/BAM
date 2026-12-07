"""`python -m sbam_api.identity.tenant_cli`: the platform operator's tenant tool (audit R5, #1270).

  create  --name N --operator ME [--admin-email E]   new tenant + organization (+ first admin)
  invite-admin --tenant-id ID --email E --operator ME   (re)send the first admin's invitation
  erase-user --tenant-id ID --user-id ID --operator ME --reason R   erase a deactivated member
  list                                               every tenant, status and user count
  suspend --tenant-id ID --operator ME --reason R    refuse every request, end Keycloak sessions
  reactivate --tenant-id ID --operator ME --reason R

Runs on the host with the DATABASE_URL and Keycloak admin settings of the API. Every change is
audited with the operator name. Prints the tenant id and status, never a secret.
"""

from __future__ import annotations

import argparse
import sys
import uuid
from collections.abc import Sequence

from sbam_contracts.identity import TenantStatus

from sbam_api.core.logging import configure_logging
from sbam_api.core.settings import keycloak_realm_url, load_settings
from sbam_api.db.session import make_engine, make_sessionmaker
from sbam_api.identity import erasure
from sbam_api.identity import tenant_admin as admin
from sbam_api.identity.keycloak_admin import KeycloakOrgs
from sbam_api.identity.keycloak_erasure import KeycloakAccounts
from sbam_api.invitations.config import InvitationConfig


def _orgs() -> KeycloakOrgs:
    settings = load_settings()
    secret = settings.keycloak_admin_client_secret
    if secret is None:
        raise admin.TenantAdminError("KEYCLOAK_ADMIN_CLIENT_SECRET is not set")
    return KeycloakOrgs(
        keycloak_realm_url(settings), settings.keycloak_admin_client_id, secret.get_secret_value()
    )


def _accounts() -> KeycloakAccounts:
    settings = load_settings()
    secret = settings.keycloak_admin_client_secret
    if secret is None:
        raise admin.TenantAdminError("KEYCLOAK_ADMIN_CLIENT_SECRET is not set")
    return KeycloakAccounts(
        keycloak_realm_url(settings), settings.keycloak_admin_client_id, secret.get_secret_value()
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tenant_cli")
    sub = parser.add_subparsers(dest="cmd", required=True)
    create = sub.add_parser("create")
    create.add_argument("--name", required=True)
    create.add_argument("--operator", required=True)
    create.add_argument("--admin-email")
    invite_cmd = sub.add_parser("invite-admin")
    invite_cmd.add_argument("--tenant-id", required=True, type=uuid.UUID)
    invite_cmd.add_argument("--email", required=True)
    invite_cmd.add_argument("--operator", required=True)
    erase = sub.add_parser("erase-user")
    erase.add_argument("--tenant-id", required=True, type=uuid.UUID)
    erase.add_argument("--user-id", required=True, type=uuid.UUID)
    erase.add_argument("--operator", required=True)
    erase.add_argument("--reason", required=True)
    sub.add_parser("list")
    for name in ("suspend", "reactivate"):
        p = sub.add_parser(name)
        p.add_argument("--tenant-id", required=True, type=uuid.UUID)
        p.add_argument("--operator", required=True)
        p.add_argument("--reason", required=True)
    args = parser.parse_args(argv)

    configure_logging()
    settings = load_settings()
    sessions = make_sessionmaker(make_engine(settings.database_url))
    try:
        with sessions() as session:
            if args.cmd == "list":
                for t in admin.list_tenants(session):
                    print(f"{t.id}\t{t.status}\t{t.users}\t{t.name}")
                return 0
            if args.cmd == "erase-user":
                out = erasure.erase_user(
                    session,
                    _accounts(),
                    tenant_id=args.tenant_id,
                    user_id=args.user_id,
                    operator=args.operator,
                    reason=args.reason,
                )
                print(
                    f"erased {out.user_id}: account_deleted={out.account_deleted} "
                    f"invitations={out.invitations_scrubbed} mail={out.mail_scrubbed} "
                    f"assignments={out.assignments_removed}"
                )
                return 0
            if args.cmd == "invite-admin":
                done_id = admin.invite_first_admin(
                    session,
                    tenant_id=args.tenant_id,
                    email=args.email,
                    operator=args.operator,
                    config=InvitationConfig.from_env(),
                )
                print(f"first administrator invited (invitation {done_id})")
                return 0
            if args.cmd == "create":
                made = admin.create_tenant(session, _orgs(), name=args.name, operator=args.operator)
                print(f"created {made.id} {made.status} {made.name}")
                if args.admin_email:
                    invite = admin.invite_first_admin(
                        session,
                        tenant_id=made.id,
                        email=args.admin_email,
                        operator=args.operator,
                        config=InvitationConfig.from_env(),
                    )
                    print(f"first administrator invited (invitation {invite})")
                return 0
            status = TenantStatus.SUSPENDED if args.cmd == "suspend" else TenantStatus.ACTIVE
            done = admin.set_status(
                session,
                tenant_id=args.tenant_id,
                status=status,
                operator=args.operator,
                reason=args.reason,
            )
            print(f"{done.id} {done.status}")
            return 0
    except admin.TenantAdminError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
