# ruff: noqa: E501
"""Live catalog probe of the connected role (execution-boundary evidence). Raw SQL lives in db/."""

from collections.abc import Sequence
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

_PROBE = """
WITH t AS (SELECT c.oid, c.relowner FROM pg_class c
            WHERE c.relnamespace='sbam'::regnamespace AND c.relname = ANY(CAST(:names AS text[])))
SELECT (r.rolsuper OR r.rolbypassrls OR r.rolcreaterole) AS privileged,
       COALESCE((SELECT bool_or(t.relowner=r.oid) FROM t), false) AS owns,
       COALESCE((SELECT bool_or(has_table_privilege(r.oid,t.oid,'INSERT')
                  OR has_table_privilege(r.oid,t.oid,'DELETE')
                  OR has_table_privilege(r.oid,t.oid,'TRUNCATE')) FROM t), true) AS table_dml,
       COALESCE((SELECT bool_or(has_column_privilege(r.oid,t.oid,a.attnum,'UPDATE'))
                   FROM t JOIN pg_attribute a ON a.attrelid=t.oid
                  WHERE a.attnum>0 AND NOT a.attisdropped AND a.attname <> 'updated_at'), true) AS col_update,
       COALESCE((SELECT bool_or(has_column_privilege(r.oid,t.oid,a.attnum,'INSERT'))
                   FROM t JOIN pg_attribute a ON a.attrelid=t.oid
                  WHERE a.attnum>0 AND NOT a.attisdropped), true) AS col_insert,
       (SELECT bool_and(COALESCE(has_function_privilege(r.oid,to_regprocedure(f),'EXECUTE'),false))
          FROM unnest(CAST(:routines AS text[])) f) AS routines_ok,
       (SELECT count(*) FROM t) AS found
  FROM pg_roles r WHERE r.rolname = current_user
"""


def probe_command_boundary(session: Session, tables: Sequence[str], routines: Sequence[str]) -> Any:
    """(privileged, owns, table_dml, col_update, col_insert, routines_ok, found) for `current_user`."""
    return session.execute(text(_PROBE), {"names": list(tables), "routines": list(routines)}).one()


_LEGACY = """
SELECT COALESCE(bool_or(
         has_table_privilege(r.oid,c.oid,'INSERT') OR has_table_privilege(r.oid,c.oid,'UPDATE')
      OR has_table_privilege(r.oid,c.oid,'DELETE') OR has_table_privilege(r.oid,c.oid,'TRUNCATE')
      OR has_any_column_privilege(r.oid,c.oid,'UPDATE') OR has_any_column_privilege(r.oid,c.oid,'INSERT')), false)
  FROM pg_roles r JOIN pg_class c ON c.relnamespace='sbam'::regnamespace AND c.relname = ANY(CAST(:names AS text[]))
 WHERE r.rolname = :role
"""


def legacy_runtime_can_write(session: Session, role: str, tables: Sequence[str]) -> bool:
    """True when the legacy shared runtime role (`sbam_app`) can still write any of `tables` directly.
    A role that does not exist cannot (False). Used to prove the authority tables are routine-only.
    """
    return bool(session.execute(text(_LEGACY), {"names": list(tables), "role": role}).scalar())
