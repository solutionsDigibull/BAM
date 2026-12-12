"""Picks the dialect-specific upsert-insert statement builder a session's bound engine supports.

`accounting/repository.py`, `accounting/ledger/repository.py`, `metering/repository.py` and
`consumer_inbox/repository.py` each sniffed `session.get_bind().dialect.name` and picked between
`pg_insert`/`sqlite_insert` the same way, each raising its own module's error on an unsupported
dialect. This is that one lookup; the error stays the caller's.
"""

from collections.abc import Callable
from typing import Any

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session


def dialect_insert(session: Session) -> Callable[..., Any] | None:
    dialect = session.get_bind().dialect.name
    return pg_insert if dialect == "postgresql" else sqlite_insert if dialect == "sqlite" else None
