"""Adapter-driven activation transaction; no CLI, subprocess or enabled services (#1387)."""

import math
import re
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from typing import Protocol, TypeVar

from boot_policy import ConsumerPlan, ReleasePlan


@dataclass(frozen=True)
class Publication:
    version: int
    generation: Path

    def __post_init__(self) -> None:
        if (
            type(self.version) is not int
            or self.version < 1
            or self.generation.parent != Path("/run/sbam")
            or re.fullmatch(rf"v{self.version}-[0-9a-f]{{32}}", self.generation.name) is None
        ):
            raise TypeError("invalid_publication")

    @property
    def settings(self) -> Path:
        return self.generation / ".compose.env"


@dataclass(frozen=True)
class Activation:
    release: ReleasePlan
    publication: Publication
    consumers: ConsumerPlan


@dataclass(frozen=True)
class Outcome:
    state: str
    error: str | None
    history: tuple[str, ...]
    activation: Activation | None
    cleanup_errors: tuple[str, ...] = ()
    publication_uncertain: bool = False
    staged: Publication | None = None


class Adapter(Protocol):
    """Trusted implementation: bound/cancel each operation by its absolute monotonic deadline.

    lock acquisition/release must be nonblocking and own the publisher lock. Metadata comes from policy
    validation, never raw settings. stop_owned preserves volumes and all generations.
    invalidate must remove readiness even after an uncertain receipt write. Concrete host
    file provenance, Docker ownership/cgroups and cancellation are separate acceptance.
    """

    def lock(self) -> AbstractContextManager[None]: ...
    def invalidate(self, deadline: float) -> None: ...
    def preflight(self, deadline: float) -> ReleasePlan: ...
    def stage(self, release: ReleasePlan, deadline: float) -> Publication: ...
    def plan(
        self, release: ReleasePlan, publication: Publication, deadline: float
    ) -> ConsumerPlan: ...
    def quiesce(self, activation: Activation, deadline: float) -> None: ...
    def recreate(self, activation: Activation, deadline: float) -> None: ...
    def verify(self, activation: Activation, deadline: float) -> None: ...
    def ready(self, activation: Activation, deadline: float) -> None: ...
    def stop_owned(self, activation: Activation, deadline: float) -> None: ...
    def record_failure(self, outcome: Outcome, deadline: float) -> None: ...


class DeadlineError(Exception):
    pass


T = TypeVar("T")


def activate(
    adapter: Adapter,
    *,
    timeout: float = 300,
    cleanup_budget: float = 30,
    clock: Callable[[], float] = monotonic,
) -> Outcome:
    """One locked attempt. Cleanup reserves part of the SAME total time budget.

    Never delete generations or roll credentials back. Call checks cannot interrupt a hung
    adapter: actual runtime cancellation must be implemented and tested before activation.
    """
    if (
        any(
            type(value) not in (int, float) or not math.isfinite(value)
            for value in (timeout, cleanup_budget)
        )
        or not 0 < cleanup_budget < timeout <= 600
    ):
        raise ValueError("invalid_deadline_budget")
    start = clock()
    if not math.isfinite(start):
        raise ValueError("invalid_clock")
    deadline, work_deadline = start + timeout, start + timeout - cleanup_budget
    history: list[str] = []
    activation: Activation | None = None
    phase = "LOCKED"
    acquired = False
    changed = False
    publishing = False
    result: Outcome | None = None
    publication: Publication | None = None
    staging_started = False
    last = start

    def check(limit: float) -> None:
        nonlocal last
        now = clock()
        if not math.isfinite(now) or now < last or now >= limit:
            raise DeadlineError()
        last = now

    def call(state: str, operation: Callable[[], T]) -> T:
        nonlocal phase
        phase = state
        check(work_deadline)
        value = operation()
        check(work_deadline)
        history.append(state)
        return value

    try:
        with adapter.lock():
            acquired = True
            history.append("LOCKED")
            try:
                call("INVALIDATED", lambda: adapter.invalidate(work_deadline))
                release = call("PREFLIGHT", lambda: adapter.preflight(work_deadline))
                if not isinstance(release, ReleasePlan):
                    raise TypeError("invalid_release_plan")
                staging_started = True

                def stage() -> Publication:
                    nonlocal publication
                    value = adapter.stage(release, work_deadline)
                    if not isinstance(value, Publication):
                        raise TypeError("invalid_publication")
                    publication = value  # retain metadata even if the post-call deadline fails
                    return value

                pinned_publication = call("STAGED", stage)
                consumers = call(
                    "PLANNED", lambda: adapter.plan(release, pinned_publication, work_deadline)
                )
                if (
                    not isinstance(release, ReleasePlan)
                    or not isinstance(consumers, ConsumerPlan)
                    or consumers.generation != pinned_publication.generation
                ):
                    raise ValueError("invalid_activation_plan")
                pinned = Activation(release, pinned_publication, consumers)
                activation = pinned
                changed = True  # quiesce may partially succeed before returning/raising
                call("QUIESCED", lambda: adapter.quiesce(pinned, work_deadline))
                call("RECREATED", lambda: adapter.recreate(pinned, work_deadline))
                call("VERIFIED", lambda: adapter.verify(pinned, work_deadline))
                publishing = True
                call("READY", lambda: adapter.ready(pinned, work_deadline))
                result = Outcome("READY", None, tuple(history), pinned, staged=publication)
            except (
                Exception,  # noqa: BLE001 - redact adapter diagnostics, retain cleanup outcome
                KeyboardInterrupt,
                SystemExit,
            ) as error:
                code = (
                    "deadline_exceeded"
                    if isinstance(error, DeadlineError)
                    else (
                        "interrupted"
                        if isinstance(error, (KeyboardInterrupt, SystemExit))
                        else phase.lower() + "_failed"
                    )
                )
                uncertain = publishing or (staging_started and publication is None)
                failures: list[str] = []

                def cleanup(name: str, operation: Callable[[], None]) -> None:
                    try:
                        check(deadline)
                        operation()
                        check(deadline)
                    except (
                        Exception,  # noqa: BLE001 - redact adapter diagnostics, retain cleanup outcome
                        KeyboardInterrupt,
                        SystemExit,
                    ):
                        failures.append(name)

                cleanup("invalidate", lambda: adapter.invalidate(deadline))
                if changed and activation is not None:
                    owned = activation
                    cleanup("stop_owned", lambda: adapter.stop_owned(owned, deadline))
                result = Outcome(
                    "CLEANUP_REQUIRED" if failures else "FAILED",
                    code,
                    tuple(history),
                    activation,
                    tuple(failures),
                    uncertain,
                    publication,
                )
                failure_outcome = result
                cleanup("record_failure", lambda: adapter.record_failure(failure_outcome, deadline))
                if failures:
                    result = Outcome(
                        "CLEANUP_REQUIRED",
                        code,
                        tuple(history),
                        activation,
                        tuple(failures),
                        uncertain,
                        publication,
                    )
        check(deadline)  # lock release is part of the total transaction budget too
    except (
        Exception,  # noqa: BLE001 - redact adapter diagnostics, retain cleanup outcome
        KeyboardInterrupt,
        SystemExit,
    ) as error:
        # A lock-exit error leaves ownership uncertain: do not mutate after losing the lock.
        return Outcome(
            "CLEANUP_REQUIRED" if acquired else "LOCK_UNAVAILABLE",
            (
                result.error
                if result and result.error
                else (
                    "deadline_exceeded"
                    if isinstance(error, DeadlineError)
                    else "lock_release_failed" if acquired else "lock_unavailable"
                )
            ),
            tuple(history),
            activation,
            (result.cleanup_errors if result else ())
            + (
                ("final_deadline" if isinstance(error, DeadlineError) else "lock_release",)
                if acquired
                else ()
            ),
            publishing or staging_started,
            publication,
        )
    if result is None:
        return Outcome("LOCK_UNAVAILABLE", "lock_unavailable", tuple(history), None)
    return result
