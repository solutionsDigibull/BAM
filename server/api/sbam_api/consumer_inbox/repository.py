"""Same-transaction receipt/effect coordinator for trusted SQL-only consumers.

This is delivery deduplication, not producer verification, economic identity, authorization
or a financial posting adapter. Caller commits before acknowledging upstream delivery.
"""

import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import event, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from sbam_api.consumer_inbox.models import ConsumerConflict, ConsumerReceipt
from sbam_api.core.ids import uuid7
from sbam_api.metering.identity import PhysicalEventKey


class InboxError(RuntimeError):
    """No acknowledgement; caller must handle transaction failure/uncertainty."""


class InboxCommitUnknownError(InboxError):
    """Trusted callback escaped its root; external reconciliation is required."""


class InboxCleanupError(InboxError):
    """No acknowledgement; caller must roll back and discard the borrowed Session."""

    cleanup_uncertain = True
    rollback_required = True


_CLEANUP_MARKER = "bam.consumer_inbox.cleanup_uncertain"
_CLEANUP_NOTE = "consumer commit-guard cleanup uncertain; rollback and discard session required"


def cleanup_uncertain(session: Session) -> bool:
    """Cleanup bookkeeping only, never actor/tenant authority or permission to commit."""
    return session.info.get(_CLEANUP_MARKER) is True


def _hash(value: str) -> None:
    if not isinstance(value, str) or re.fullmatch(r"sha256:[a-f0-9]{64}", value) is None:
        raise InboxError("exact canonical evidence digest required")


@dataclass(frozen=True, slots=True)
class Delivery:
    consumer_id: uuid.UUID
    source: PhysicalEventKey
    source_fingerprint: str
    tenant_id: uuid.UUID

    def __post_init__(self) -> None:
        for value in (self.consumer_id, self.tenant_id):
            if not isinstance(value, uuid.UUID) or not value.int:
                raise InboxError("explicit enrolled consumer and tenant required")
        if not isinstance(self.source, PhysicalEventKey):
            raise InboxError("canonical source identity required")
        _hash(self.source_fingerprint)


@dataclass(frozen=True, slots=True)
class InboxResult:
    outcome: Literal["APPLIED", "REPLAY", "QUARANTINED"]
    receipt_id: uuid.UUID
    effect_sha256: str | None = None
    conflict_id: uuid.UUID | None = None


class ConsumerInbox:
    def __init__(self, session: Session) -> None:
        self.session = session

    def _insert(self, model: type[Any], values: dict[str, Any]) -> bool:
        dialect = self.session.get_bind().dialect.name
        factory = (
            pg_insert if dialect == "postgresql" else sqlite_insert if dialect == "sqlite" else None
        )
        if factory is None:
            raise InboxError("unsupported inbox database")
        return (
            self.session.scalar(
                factory(model).values(**values).on_conflict_do_nothing().returning(model.id)
            )
            is not None
        )

    def consume(self, delivery: Delivery, effect: Callable[[Session], str]) -> InboxResult:
        """Call only after required authority/finance guards on the SAME active root.

        Callback is trusted SQL-only code: no commit, rollback, extra connection, provider
        call or Session mutation. A receipt is not confirmation until caller commit succeeds.
        """
        session = self.session
        if cleanup_uncertain(session):
            raise InboxCleanupError(_CLEANUP_NOTE)
        root = session.get_transaction()
        parent_savepoint = session.get_nested_transaction()
        if (
            root is None
            or not root.is_active
            or (parent_savepoint is not None and not parent_savepoint.is_active)
        ):
            raise InboxError("active caller-owned root transaction required")
        if session.new or session.dirty or session.deleted:
            raise InboxError("flush staged caller state before inbox savepoint")
        connection = session.connection()
        physical_root = connection.get_transaction()
        identity = delivery.source.digest()
        with session.begin_nested() as owned_savepoint:
            created = self._insert(
                ConsumerReceipt,
                {
                    "id": uuid7(),
                    "consumer_id": delivery.consumer_id,
                    "source_identity": identity,
                    "source_fingerprint": delivery.source_fingerprint,
                    "tenant_id": delivery.tenant_id,
                    "state": "PENDING",
                    "effect_sha256": None,
                },
            )
            row = session.scalar(
                select(ConsumerReceipt)
                .where(
                    ConsumerReceipt.consumer_id == delivery.consumer_id,
                    ConsumerReceipt.source_identity == identity,
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if row is None:
                raise InboxError("receipt winner not visible; retry whole transaction")
            if (
                row.tenant_id != delivery.tenant_id
                or row.source_fingerprint != delivery.source_fingerprint
            ):
                self._insert(
                    ConsumerConflict,
                    {
                        "id": uuid7(),
                        "receipt_id": row.id,
                        "tenant_id": delivery.tenant_id,
                        "source_fingerprint": delivery.source_fingerprint,
                    },
                )
                conflict = session.scalar(
                    select(ConsumerConflict).where(
                        ConsumerConflict.receipt_id == row.id,
                        ConsumerConflict.tenant_id == delivery.tenant_id,
                        ConsumerConflict.source_fingerprint == delivery.source_fingerprint,
                    )
                )
                if conflict is None:
                    raise InboxError("quarantine winner not visible; retry whole transaction")
                return InboxResult("QUARANTINED", row.id, conflict_id=conflict.id)
            if not created:
                if row.state != "APPLIED" or row.effect_sha256 is None:
                    raise InboxError("incomplete receipt cannot authorize replay")
                return InboxResult("REPLAY", row.id, row.effect_sha256)

            def refuse_commit(_session: Session) -> None:
                raise InboxError("consumer callback cannot own transaction commit")

            def require_owned_root() -> None:
                if (
                    session.get_transaction() is not root
                    or not root.is_active
                    or session.get_nested_transaction() is not owned_savepoint
                    or not owned_savepoint.is_active
                    or owned_savepoint.parent is not (parent_savepoint or root)
                    or connection.get_transaction() is not physical_root
                    or physical_root is None
                    or not physical_root.is_active
                ):
                    raise InboxCommitUnknownError(
                        "consumer root ownership lost; reconcile before retry"
                    )

            try:
                event.listen(session, "before_commit", refuse_commit)
            except BaseException as installation_error:
                # Registration may have partly succeeded. No effect has run, but this
                # Session is never safe to reuse on a guess. Do not leak listener text.
                session.info[_CLEANUP_MARKER] = True
                try:
                    event.remove(session, "before_commit", refuse_commit)
                except BaseException:
                    session.info[_CLEANUP_MARKER] = True
                if not isinstance(installation_error, Exception):
                    BaseException.add_note(installation_error, _CLEANUP_NOTE)
                    raise
            if cleanup_uncertain(session):
                raise InboxCleanupError(
                    "consumer commit guard unavailable; discard session"
                ) from None

            primary: BaseException | None = None
            try:
                result = effect(session)
                require_owned_root()
                _hash(result)
                session.flush()
                require_owned_root()
            except BaseException as error:
                primary = error
                raise
            finally:
                detached = True
                try:
                    event.remove(session, "before_commit", refuse_commit)
                except BaseException as detach_error:
                    detached = False
                    session.info[_CLEANUP_MARKER] = True
                    if primary is not None:
                        BaseException.add_note(primary, _CLEANUP_NOTE)
                    elif not isinstance(detach_error, Exception):
                        BaseException.add_note(detach_error, _CLEANUP_NOTE)
                        raise
                if not detached and primary is None:
                    raise InboxCleanupError(_CLEANUP_NOTE) from None
            changed = session.scalar(
                update(ConsumerReceipt)
                .where(
                    ConsumerReceipt.id == row.id,
                    ConsumerReceipt.state == "PENDING",
                )
                .values(state="APPLIED", effect_sha256=result)
                .returning(ConsumerReceipt.id)
            )
            require_owned_root()
            if changed != row.id:
                raise InboxError("receipt completion lost expected pending state")
            return InboxResult("APPLIED", row.id, result)
