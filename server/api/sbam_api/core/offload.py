"""Async-side helpers for the synchronous SQLAlchemy layer (audit P1-4).

The request handlers that talk to Temporal are `async def`, while every repository call is
blocking. Each step of that work runs with `asyncio.to_thread` (it copies the context, so the
request's holder, tenant and tracing follow it). `session_scope` is the matching
`with sessions() as session`: a session that is still in a read transaction when its block ends
(a replayed idempotency key, an early return) is rolled back on `close()`, which is a database
round trip, so the close runs in a thread as well.
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.orm import Session, sessionmaker


@asynccontextmanager
async def session_scope(factory: sessionmaker[Session]) -> AsyncIterator[Session]:
    """`with factory() as session`, closing on a worker thread.

    Opening a session does no I/O (the connection is taken on first use), so it stays on the
    loop: a cancelled request then cannot lose a session that was created in a thread. Use the
    session one step at a time, each step in `asyncio.to_thread`, never from two threads at once.
    """
    session = factory()
    try:
        yield session
    finally:
        await asyncio.to_thread(session.close)
