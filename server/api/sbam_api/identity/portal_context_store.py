"""Storage PORT for `portal_contexts.BrowserSession` (#1559 second slice), plus an in-memory
reference adapter for tests/dev. No Postgres adapter or migration here: holding more than one
portal context in one browser session crosses tenants (shared identity OR separate accounts per
§1), and committing to a schema for that before the epic's own required design kickoff risks
exactly the "two migrations, one head" problem AGENTS.md already warns about. A real adapter
replaces `InMemoryBrowserSessionStore` behind the same `BrowserSessionStore` Protocol.

Two problems this module owns that the pure `portal_contexts` module deliberately does not:

1. **Lookup by a rotating identifier** (§3.6, acceptance test #8): the browser presents
   `browser_session_id`, which changes on every successful switch. The store indexes by it but
   keys serialization and persistence by the underlying, never-rotating `family_id`, exactly
   mirroring `session_models.py`'s existing `family_id`/`family_generation` split for the
   single-portal case. The moment a family rotates, its old `browser_session_id` is deleted from
   the lookup index — not merely superseded — so a stale cookie resolves to nothing (401), not to
   an old value.
2. **Concurrent-switch serialization** (§3, acceptance test #9): optimistic concurrency keyed by
   `(family_id, revision)`. Two callers that both loaded revision N and both tried to persist a
   change can't both win: the second `replace()` sees a revision mismatch and raises
   `ConflictError`, never silently overwriting the first caller's result. This is the same shape as
   `session_transactions.Coordinator`'s own revision-gated compare-and-set, scaled down to not
   need a real transaction yet.
"""

import threading
from dataclasses import dataclass
from typing import Protocol

from sbam_api.identity.portal_contexts import BrowserSession


class ConflictError(Exception):
    """Raised by `replace()`: the caller's `expected_revision` is no longer current, OR the
    `previous_browser_session_id` it read no longer resolves to this family (already rotated away
    by a switch that committed first). The caller must reload and retry — this module does not."""


@dataclass(frozen=True)
class StoredBrowserSession:
    session: BrowserSession
    revision: int

    def __post_init__(self) -> None:
        if type(self.revision) is not int or self.revision < 1:
            raise ValueError("revision must be a positive integer")


class BrowserSessionStore(Protocol):
    def load(self, browser_session_id: str) -> StoredBrowserSession | None:
        """None for an unknown OR already-rotated-away identifier (§3.6/#8) — the caller cannot
        tell those apart, and must not: both are "sign in again", with no side effects."""
        ...

    def create(self, session: BrowserSession) -> StoredBrowserSession:
        """A brand-new family (its first portal context). Raises `ConflictError` if `family_id` is
        already in use (create is not an upsert)."""
        ...

    def replace(
        self, *, previous_browser_session_id: str, expected_revision: int, updated: BrowserSession
    ) -> StoredBrowserSession:
        """Persist `updated` (same family as the record currently resolved by
        `previous_browser_session_id`) iff that record's revision is still `expected_revision`.
        Commits the identifier rotation atomically with the state change: once this returns, the
        old identifier is gone from lookup, whether or not `updated.browser_session_id` changed.
        """
        ...


class InMemoryBrowserSessionStore:
    """Reference only: process-local, not durable, and its single process-wide lock serializes
    ALL families (fine for tests; a real adapter locks per-family, e.g. `SELECT ... FOR UPDATE`
    on the family row, matching `repositories/central_authority.py`'s existing lock-then-decide
    shape)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._by_identifier: dict[str, str] = {}  # browser_session_id -> family_id
        self._by_family: dict[str, StoredBrowserSession] = {}

    def load(self, browser_session_id: str) -> StoredBrowserSession | None:
        with self._lock:
            family_id = self._by_identifier.get(browser_session_id)
            if family_id is None:
                return None
            return self._by_family.get(family_id)

    def create(self, session: BrowserSession) -> StoredBrowserSession:
        with self._lock:
            if session.family_id in self._by_family:
                raise ConflictError("family already exists")
            stored = StoredBrowserSession(session, revision=1)
            self._by_family[session.family_id] = stored
            self._by_identifier[session.browser_session_id] = session.family_id
            return stored

    def replace(
        self, *, previous_browser_session_id: str, expected_revision: int, updated: BrowserSession
    ) -> StoredBrowserSession:
        with self._lock:
            family_id = self._by_identifier.get(previous_browser_session_id)
            if family_id is None or family_id != updated.family_id:
                raise ConflictError("stale or unknown browser session identifier")
            current = self._by_family.get(family_id)
            if current is None or current.revision != expected_revision:
                raise ConflictError("revision is no longer current")
            stored = StoredBrowserSession(updated, revision=current.revision + 1)
            del self._by_identifier[previous_browser_session_id]
            self._by_identifier[updated.browser_session_id] = family_id
            self._by_family[family_id] = stored
            return stored
