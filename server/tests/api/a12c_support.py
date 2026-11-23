"""Helpers for the A-12c (#670) router-group tests: count the sessions a request opens."""

from typing import Any, Protocol

from sqlalchemy.orm import Session, sessionmaker


class Counting(sessionmaker[Session]):
    """A sessionmaker that counts the sessions it hands out."""

    opened = 0

    def __call__(self, **local_kw: Any) -> Session:
        type(self).opened += 1
        return super().__call__(**local_kw)


class Counted(Protocol):
    sessions: sessionmaker[Session]
    client: Any


def count_sessions(h: Counted) -> None:
    """Make `h` (a harness on `test_projects.Harness`) count every session the app opens."""
    counting = Counting(h.sessions.kw["bind"], expire_on_commit=False)
    h.sessions = counting  # the user directory reads `h.sessions` on every call
    h.client.app.state.sessions = counting


def opened_by(call: Any) -> tuple[int, Any]:
    """Run `call()` and return how many sessions it opened, with its result."""
    before = Counting.opened
    result = call()
    return Counting.opened - before, result
