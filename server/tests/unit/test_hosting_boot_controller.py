"""#1387: virtual clocks/faults only; no actual Vault/Docker/systemd adapters."""

import importlib
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import FrozenInstanceError
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/hosting"))
controller = importlib.import_module("boot_controller")
policy = importlib.import_module("boot_policy")
GEN = Path("/run/sbam/v1-" + "a" * 32)


class Fake:
    def __init__(self) -> None:
        self.now = 100.0
        self.locked = False
        self.trace: list[str] = []
        self.fail: dict[str, type[BaseException]] = {}
        self.delay: dict[str, float] = {}
        self.marker = False
        self.running = False
        self.release = policy.ReleasePlan("r1", "dev", ("core",), (), {"API": "digest"})
        self.publication = controller.Publication(1, GEN)
        self.consumers = policy.ConsumerPlan(
            ("api",), ("api",), {"api": "digest"}, {"api": 1024}, GEN
        )
        self.receipts: list[Any] = []
        self.plans: list[Any] = []

    def visit(self, name: str) -> None:
        assert self.locked
        self.trace.append(name)
        self.now += self.delay.pop(name, 0)
        if name in self.fail:
            raise self.fail[name]("synthetic-sensitive")

    @contextmanager
    def lock(self) -> Iterator[None]:
        if self.locked or "lock" in self.fail:
            raise RuntimeError("synthetic-sensitive")
        self.locked = True
        try:
            yield
        finally:
            self.locked = False
            self.now += self.delay.pop("unlock", 0)
            if "unlock" in self.fail:
                raise RuntimeError("synthetic-sensitive")

    def invalidate(self, deadline: float) -> None:
        self.visit("invalidate")
        self.marker = False

    def preflight(self, deadline: float) -> Any:
        self.visit("preflight")
        return self.release

    def stage(self, release: Any, deadline: float) -> Any:
        assert release is self.release
        self.visit("stage")
        return self.publication

    def plan(self, release: Any, publication: Any, deadline: float) -> Any:
        assert publication is self.publication
        self.visit("plan")
        return self.consumers

    def quiesce(self, activation: Any, deadline: float) -> None:
        self.plans.append(activation)
        self.visit("quiesce")
        self.running = False

    def recreate(self, activation: Any, deadline: float) -> None:
        self.plans.append(activation)
        self.running = True  # can create a partial set before failing
        self.visit("recreate")

    def verify(self, activation: Any, deadline: float) -> None:
        self.plans.append(activation)
        self.visit("verify")

    def ready(self, activation: Any, deadline: float) -> None:
        self.plans.append(activation)
        self.marker = True  # simulate publication then a lost response
        self.visit("ready")

    def stop_owned(self, activation: Any, deadline: float) -> None:
        self.visit("stop_owned")
        self.running = False

    def record_failure(self, outcome: Any, deadline: float) -> None:
        self.visit("record_failure")
        self.receipts.append(outcome)

    def run(self) -> Any:
        return controller.activate(self, timeout=60, cleanup_budget=10, clock=lambda: self.now)


def test_boottx_t01_order_lock_pins_and_immutable_ready() -> None:
    fake = Fake()
    outcome = fake.run()
    assert outcome.state == "READY" and fake.marker and fake.running
    assert fake.trace == [
        "invalidate",
        "preflight",
        "stage",
        "plan",
        "quiesce",
        "recreate",
        "verify",
        "ready",
    ]
    assert all(item is outcome.activation for item in fake.plans)
    assert outcome.staged.settings == GEN / ".compose.env"
    assert not fake.locked and not fake.receipts
    with pytest.raises(FrozenInstanceError):
        outcome.state = "changed"


@pytest.mark.parametrize(
    "phase", ["preflight", "stage", "plan", "quiesce", "recreate", "verify", "ready"]
)
@pytest.mark.parametrize("error", [RuntimeError, KeyboardInterrupt, SystemExit])
def test_boottx_t03_every_fault_withholds_ready_and_preserves_metadata(
    phase: str, error: type[BaseException]
) -> None:
    fake = Fake()
    fake.fail[phase] = error
    outcome = fake.run()
    assert outcome.state == "FAILED"
    assert not fake.marker and not fake.running and not fake.locked
    assert outcome.error == (
        "interrupted"
        if error is not RuntimeError
        else {
            "preflight": "preflight_failed",
            "stage": "staged_failed",
            "plan": "planned_failed",
            "quiesce": "quiesced_failed",
            "recreate": "recreated_failed",
            "verify": "verified_failed",
            "ready": "ready_failed",
        }[phase]
    )
    assert "synthetic-sensitive" not in repr(outcome)
    assert bool("stop_owned" in fake.trace) == (phase in {"quiesce", "recreate", "verify", "ready"})
    assert outcome.publication_uncertain == (phase in {"stage", "ready"})
    if phase in {"plan", "quiesce", "recreate", "verify", "ready"}:
        assert outcome.staged == fake.publication


@pytest.mark.parametrize(
    "phase", ["invalidate", "preflight", "stage", "plan", "quiesce", "recreate", "verify", "ready"]
)
def test_boottx_t02_deadline_after_blocking_step_runs_reserved_cleanup(phase: str) -> None:
    fake = Fake()
    fake.delay[phase] = 50
    outcome = fake.run()
    assert outcome.error == "deadline_exceeded" and outcome.state == "FAILED"
    assert not fake.marker and not fake.running
    if phase == "stage":
        assert outcome.staged == fake.publication
    assert fake.now == 150


@pytest.mark.parametrize("cleanup", ["invalidate", "stop_owned", "record_failure"])
def test_boottx_t03_cleanup_failure_keeps_original_error(cleanup: str) -> None:
    fake = Fake()
    fake.fail.update(ready=RuntimeError)
    # Initial invalidation must pass; fail only the cleanup call.
    original = fake.ready

    def fail_cleanup(activation: Any, deadline: float) -> None:
        fake.fail[cleanup] = RuntimeError
        original(activation, deadline)

    fake.ready = fail_cleanup  # type: ignore[method-assign]
    outcome = fake.run()
    assert outcome.state == "CLEANUP_REQUIRED" and outcome.error == "ready_failed"
    assert cleanup in outcome.cleanup_errors and outcome.publication_uncertain
    assert "synthetic-sensitive" not in repr(outcome)


def test_boottx_t02_total_budget_exhaustion_reports_cleanup_required() -> None:
    fake = Fake()
    fake.delay["recreate"] = 61
    outcome = fake.run()
    assert outcome.state == "CLEANUP_REQUIRED" and outcome.error == "deadline_exceeded"
    assert outcome.cleanup_errors == (
        "invalidate",
        "stop_owned",
        "record_failure",
        "final_deadline",
    )
    assert fake.running  # actual cleanup cannot be claimed when its budget is gone


@pytest.mark.parametrize("failure", ["lock", "unlock"])
def test_boottx_t04_lock_failure_never_claims_ready(failure: str) -> None:
    fake = Fake()
    fake.fail[failure] = RuntimeError
    outcome = fake.run()
    assert outcome.state == ("LOCK_UNAVAILABLE" if failure == "lock" else "CLEANUP_REQUIRED")
    if failure == "lock":
        assert not fake.trace
    else:
        assert outcome.publication_uncertain and outcome.staged == fake.publication


def test_boottx_t04_competing_activation_does_not_mutate_under_foreign_lock() -> None:
    fake = Fake()
    with fake.lock():
        assert fake.run().state == "LOCK_UNAVAILABLE"
        assert not fake.trace and fake.locked


def test_boottx_t04_mismatched_generation_never_recreates() -> None:
    fake = Fake()
    fake.consumers = policy.ConsumerPlan(("api",), ("api",), {}, {}, Path("/other"))
    outcome = fake.run()
    assert outcome.state == "FAILED" and outcome.error == "planned_failed"
    assert "quiesce" not in fake.trace and outcome.staged == fake.publication


@pytest.mark.parametrize(
    "timeout,cleanup", [(0, 1), (60, 60), (float("inf"), 1), (True, 1), (601, 1), (60, -1)]
)
def test_boottx_t02_invalid_budgets_have_no_side_effect(timeout: float, cleanup: float) -> None:
    fake = Fake()
    with pytest.raises(ValueError, match="invalid_deadline_budget"):
        controller.activate(fake, timeout=timeout, cleanup_budget=cleanup)
    assert not fake.trace


@pytest.mark.parametrize("phase", ["preflight", "stage", "plan"])
def test_boottx_t04_invalid_adapter_metadata_never_stops_consumers(phase: str) -> None:
    fake = Fake()
    setattr(
        fake, {"preflight": "release", "stage": "publication", "plan": "consumers"}[phase], None
    )
    outcome = fake.run()
    assert outcome.state == "FAILED" and "quiesce" not in fake.trace
    assert "synthetic-sensitive" not in repr(outcome)


def test_boottx_t02_clock_regression_refuses_activation() -> None:
    fake = Fake()
    fake.delay["preflight"] = -1
    outcome = fake.run()
    assert outcome.error == "deadline_exceeded" and outcome.state == "CLEANUP_REQUIRED"
    assert "stage" not in fake.trace


def test_boottx_t03_failed_unlock_does_not_mask_initiating_error() -> None:
    fake = Fake()
    fake.fail.update(verify=RuntimeError, unlock=RuntimeError)
    outcome = fake.run()
    assert outcome.state == "CLEANUP_REQUIRED" and outcome.error == "verified_failed"
    assert outcome.cleanup_errors == ("lock_release",)
    assert not fake.running and not fake.marker


def test_boottx_t03_initial_invalidation_failure_never_advances() -> None:
    fake = Fake()
    fake.marker = True
    fake.fail["invalidate"] = RuntimeError
    outcome = fake.run()
    assert outcome.state == "CLEANUP_REQUIRED" and outcome.error == "invalidated_failed"
    assert "preflight" not in fake.trace and "invalidate" in outcome.cleanup_errors


def test_boottx_t04_later_staging_does_not_change_pinned_activation() -> None:
    fake = Fake()
    original = fake.verify

    def later_stage(activation: Any, deadline: float) -> None:
        fake.publication = controller.Publication(2, Path("/run/sbam/v2-" + "b" * 32))
        original(activation, deadline)

    fake.verify = later_stage  # type: ignore[method-assign]
    outcome = fake.run()
    assert outcome.state == "READY" and outcome.staged.generation == GEN
    assert all(item.publication.generation == GEN for item in fake.plans)
    assert all(item.consumers.generation == GEN for item in fake.plans)


@pytest.mark.parametrize("elapsed", [61, -1, float("nan"), float("inf")])
def test_boottx_t02_invalid_lock_release_clock_cannot_return_ready(elapsed: float) -> None:
    fake = Fake()
    fake.delay["unlock"] = elapsed
    outcome = fake.run()
    assert outcome.state == "CLEANUP_REQUIRED" and outcome.error == "deadline_exceeded"
    assert outcome.cleanup_errors == ("final_deadline",) and outcome.publication_uncertain
    assert outcome.staged == fake.publication and not fake.locked
    assert fake.trace[-1] == "ready"  # never mutate resources after the lock is released
