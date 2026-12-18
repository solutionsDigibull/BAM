"""Install-time privileges of the compose OWNER login (`sbam`), granted for one install and revoked after (release 20261217).

The routing installer needs the owner to create per-tenant principal roles (CREATEROLE) and to SET ROLE to the platform
routine owner and the guard owner. Nothing at runtime needs either: the API and workers connect as `sbam_app` or as a
per-tenant principal, and migrations never SET ROLE. So the owner holds them only inside `with_install_privileges`, and
`revoke` is idempotent and also runs on a re-up, which corrects a database an older installer left over-privileged.

`root` is any object with `execute(sql)` (a psycopg connection as the cluster superuser). Only fixed SQL and quoted role
names are used; no password or value is handled here.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol

GUARD_OWNER = "bam_guard_owner"


class Executor(Protocol):
    def execute(self, sql: str) -> Any: ...


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def grant(root: Executor, owner: str, platform_owner: str) -> None:
    root.execute(f"ALTER ROLE {_q(owner)} CREATEROLE")
    # PostgreSQL 16: a creator gets ADMIN only, not SET/INHERIT, unless told otherwise.
    root.execute(f"ALTER ROLE {_q(owner)} SET createrole_self_grant = 'set, inherit'")
    root.execute(f"GRANT {_q(GUARD_OWNER)} TO {_q(owner)} WITH SET TRUE, INHERIT TRUE")
    root.execute(f"GRANT {_q(platform_owner)} TO {_q(owner)} WITH SET TRUE, INHERIT TRUE")


def revoke_statements(owner: str, platform_owner: str, runtime_roles: tuple[str, ...]) -> list[str]:
    """Idempotent: each statement is a no-op when the role is missing or the privilege is already absent."""
    statements: list[str] = []
    for member in (owner, *runtime_roles):
        statements.append(
            "DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname = "
            f"'{member}') THEN EXECUTE 'ALTER ROLE {_q(member)} NOCREATEROLE'; END IF; END $$"
        )
        for parent in (GUARD_OWNER, platform_owner):
            statements.append(
                "DO $$ BEGIN IF EXISTS (SELECT FROM pg_auth_members m JOIN pg_roles r ON r.oid = m.roleid "
                "JOIN pg_roles u ON u.oid = m.member "
                f"WHERE r.rolname = '{parent}' AND u.rolname = '{member}') THEN "
                f"EXECUTE 'REVOKE {_q(parent)} FROM {_q(member)}'; END IF; END $$"
            )
    statements.append(
        "DO $$ BEGIN IF EXISTS (SELECT FROM pg_roles WHERE rolname = "
        f"'{owner}') THEN EXECUTE 'ALTER ROLE {_q(owner)} RESET createrole_self_grant'; END IF; END $$"
    )
    return statements


def revoke(
    root: Executor, owner: str, platform_owner: str, runtime_roles: tuple[str, ...] = ("sbam_app",)
) -> None:
    for statement in revoke_statements(owner, platform_owner, runtime_roles):
        root.execute(statement)


def with_install_privileges(
    root: Executor,
    owner: str,
    platform_owner: str,
    install: Callable[[], None],
    runtime_roles: tuple[str, ...] = ("sbam_app",),
) -> None:
    """Grant, run the install, and revoke even when the install fails."""
    grant(root, owner, platform_owner)
    try:
        install()
    finally:
        revoke(root, owner, platform_owner, runtime_roles)
