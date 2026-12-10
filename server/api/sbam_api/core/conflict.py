"""One idiom for a lost write race, shared by every writer that runs on both execution paths."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from sbam_api.core.conventions import ApiError
from sbam_api.db.repository import StaleRowVersion


@contextmanager
def conflict_scope(
    session: Session,
    in_command: bool,
    factory: Callable[[], ApiError],
    catch: tuple[type[Exception], ...] = (IntegrityError, StaleRowVersion),
) -> Iterator[None]:
    """A lost write race is the precise 409 `factory()` builds, in both execution paths.

    Direct path: the original `rollback()` then raise (its root is not nested, which the request
    write guard needs). Joined command (`in_command`): the writes run in a SAVEPOINT and the
    refusal is raised from inside the business callback (the command refuses `rollback()`, and an
    escaped IntegrityError would be a 503); the outer joined transaction stays usable."""
    if not in_command:
        try:
            yield
        except catch:
            session.rollback()
            raise factory() from None
        return
    try:
        with session.begin_nested():
            yield
    except catch:
        raise factory() from None
