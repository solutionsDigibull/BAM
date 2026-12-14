"""Backend termination for retired fixed LOGINs: a separate privileged lifecycle identity.

The runtime principals never hold this power. The adapter is constructed from a trusted maintenance
DSN that only the lifecycle operator owns; it terminates the backends of one exact LOGIN and nothing
else (never its own session, never a superuser backend).
"""

import re

import psycopg


class PgBackendTerminator:
    def __init__(self, maintenance_dsn: str) -> None:
        self._dsn = maintenance_dsn

    def terminate(self, login: str) -> int:
        if re.fullmatch(r"[a-z][a-z0-9_]{0,62}", login) is None:
            raise ValueError("restricted PostgreSQL LOGIN identifier required")
        with psycopg.connect(self._dsn, autocommit=True, connect_timeout=3) as conn:
            rows = conn.execute(
                "SELECT pg_terminate_backend(a.pid) FROM pg_stat_activity a "
                "JOIN pg_roles r ON r.oid=a.usesysid "
                "WHERE a.usename=%s AND a.pid<>pg_backend_pid() "
                "AND NOT r.rolsuper",
                (login,),
            ).fetchall()
        return len(rows)
