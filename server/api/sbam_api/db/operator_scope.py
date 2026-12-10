"""Explicit, logged marker for INTERNAL-OPERATOR repositories (NULL-tenant platform rows).

This is NOT a database mechanism: it sets no SQL setting and bypasses nothing. It only records, on
one session, that an already-authorized internal-operator code path is running, so the
`InternalOperatorContext` repository (platform approvals/provisioning rows with no tenant) refuses a
session that was not explicitly opened for it. Platform rows are invisible to every fixed tenant
principal (the barrier never matches a NULL tenant); the operator channel that may read them is the
separate restricted authority, not a tenant credential.
"""

import logging
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy.orm import Session

log = logging.getLogger("sbam_api.operator_scope")
OPERATOR_KEY = "operator_scope"


@contextmanager
def operator_scope(session: Session, reason: str) -> Iterator[None]:
    log.info("operator scope on: %s", reason)
    session.info[OPERATOR_KEY] = True
    try:
        yield
    finally:
        session.info.pop(OPERATOR_KEY, None)
        log.info("operator scope off: %s", reason)
