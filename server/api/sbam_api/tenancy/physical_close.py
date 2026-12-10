"""Checked physical close for an exclusively owned Engine, before pool error swallowing.

PoolEvents.close fires BEFORE the driver call. It is not a receipt for freed capacity.
No socket probe, SQL, retry, credential access or automatic budget reset is performed here.
"""

from collections.abc import Callable
from typing import Any, Protocol, cast

from sqlalchemy import Engine, event


class PhysicalCloseError(RuntimeError):
    """Fixed redacted diagnostic; a driver error must not enter pool logs or public errors."""


class _CloseHooks(Protocol):
    # Explicit adapter for installing per-owned-Engine dialect callables. This does not
    # mutate the dialect class or another Engine's hooks.
    do_close: Callable[[Any], None]
    do_terminate: Callable[[Any], None]


class PhysicalCloseGuard:
    """Own one Engine's close/terminate hooks until all watched connections are closed.

    Callbacks must be idempotent. on_closed runs only AFTER checked driver closure;
    on_uncertain must retain admission before its ExitStack can be finalized or discarded.
    Call forget only after consuming a confirmed result (for long-lived pools). Unknown
    handles remain strongly held; restoring hooks while handles are unclosed is refused.
    """

    def __init__(
        self,
        engine: Engine,
        *,
        on_closed: Callable[[object], None] | None = None,
        on_uncertain: Callable[[object], None] | None = None,
    ) -> None:
        if getattr(engine, "_bam_physical_close_guard", None) is not None:
            raise PhysicalCloseError("engine physical close guard already owned")
        self.engine, self.on_closed, self.on_uncertain = engine, on_closed, on_uncertain
        self._hooks = cast(_CloseHooks, engine.dialect)
        self._close = self._hooks.do_close
        self._terminate = self._hooks.do_terminate
        self._open: dict[int, object] = {}
        self._closed: dict[int, object] = {}
        self._closing: set[int] = set()
        self.had_failure = False
        self._active = True
        self._hooks.do_close = self.close
        self._hooks.do_terminate = self.terminate
        engine._bam_physical_close_guard = self  # type: ignore[attr-defined]
        event.listen(engine, "connect", self._connected)

    def _connected(self, raw: object, _record: object) -> None:
        self.watch(raw)  # includes replacement DBAPIs after disconnect/revalidation

    def watch(self, raw: object) -> None:
        if not self._active:
            raise PhysicalCloseError("engine physical close guard retired")
        self._open[id(raw)] = raw

    def confirmed(self, raw: object) -> bool:
        return self._closed.get(id(raw)) is raw and id(raw) not in self._open

    @property
    def unclosed_count(self) -> int:
        return len(self._open)

    def forget(self, raw: object) -> None:
        if not self.confirmed(raw):
            raise PhysicalCloseError("cannot forget unconfirmed physical connection")
        del self._closed[id(raw)]

    def _invoke(self, raw: Any, operation: Callable[[Any], None]) -> None:
        identity = id(raw)
        if identity in self._closing:
            # The default terminate implementation calls do_close. Only its outer call
            # owns receipt/callback delivery; do not mistake that delegation for a retry.
            operation(raw)
            return
        self._closing.add(identity)
        failed = False
        try:
            try:
                operation(raw)
                # psycopg exposes a real closed flag. For DBAPIs without one (SQLite
                # tests), successful checked close is the driver's API guarantee.
                status = getattr(raw, "closed", None)
                if status is not None and (type(status) not in (bool, int) or status != 1):
                    failed = True
            except BaseException:
                failed = True
            if failed:
                self.had_failure = True
                self._closed.pop(identity, None)
                self._open[identity] = raw
                if self.on_uncertain is not None:
                    try:
                        self.on_uncertain(raw)
                    except BaseException:
                        self.had_failure = True
                # Raise outside the driver except, suppressing any enclosing caller error
                # too. SQLAlchemy may log this; never attach the driver's private message.
                raise PhysicalCloseError("database physical closure unverified") from None
            duplicate = self._closed.get(identity) is raw
            self._open.pop(identity, None)
            self._closed[identity] = raw
            if not duplicate and self.on_closed is not None:
                try:
                    self.on_closed(raw)
                except BaseException:
                    self.had_failure = True
                    raise PhysicalCloseError("physical close accounting callback failed") from None
        finally:
            self._closing.discard(identity)

    def close(self, raw: Any) -> None:
        self._invoke(raw, self._close)

    def terminate(self, raw: Any) -> None:
        self._invoke(raw, self._terminate)

    def restore(self) -> None:
        if self._open:
            raise PhysicalCloseError("unconfirmed physical connections remain")
        if not self._active:
            return
        if self._hooks.do_close != self.close or self._hooks.do_terminate != self.terminate:
            raise PhysicalCloseError("engine close hook ownership changed")
        self._hooks.do_close = self._close
        self._hooks.do_terminate = self._terminate
        event.remove(self.engine, "connect", self._connected)
        self.engine._bam_physical_close_guard = None  # type: ignore[attr-defined]
        self._active = False
