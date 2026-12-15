"""A revoked or expired run must never reach a Cognee write.

A Cognee write is an external effect no rollback undoes, and `build_version` made them with only
a tenant-existence check. `build._live` (-> `fenced.assert_run_live`) now runs immediately before
every Cognee operation that writes: ensure_dataset, delete_dataset, each add, prune and cognify.

The strong test: refuse the run at EACH gate in turn and require that Cognee saw exactly the calls
a normal run made before that gate, and none after it. A gate removed (or moved after its call)
makes the refused run's call log longer than the truncated normal log.
"""

import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from knowledge_db import World
from sbam_workers import fenced
from sbam_workers.knowledge import build
from temporalio.exceptions import ApplicationError


class Recorder:
    """One shared event log: each gate and each Cognee call, in order."""

    def __init__(self, refuse_at: int | None) -> None:
        self.events: list[str] = []
        self.gates = 0
        self.refuse_at = refuse_at

    def gate(self, pool: Any, tenant: uuid.UUID, run: Any) -> None:
        self.gates += 1
        self.events.append("GATE")
        if self.refuse_at == self.gates:
            raise ApplicationError(
                "the run is no longer authorized", type="RunRefused", non_retryable=True
            )


def run_build(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, refuse_at: int | None) -> Recorder:
    rec = Recorder(refuse_at)
    world = World(tmp_path / f"w-{refuse_at}")
    world.docs("Quote one: brackets, 12 mm steel", "Quote two: housings, 3 mm aluminium")
    world.master_doc("Costing standard: scrap allowance 1.5%")
    original = world.cognee._call

    def call(name: str) -> None:
        rec.events.append(name)
        original(name)

    monkeypatch.setattr(world.cognee, "_call", call)
    monkeypatch.setattr(build, "assert_run_live", rec.gate)
    try:
        world.build(world.run_input())
    except ApplicationError as exc:
        assert exc.type == "RunRefused" and exc.non_retryable
    return rec


def test_g01_a_normal_run_gates_each_cognee_operation_once_and_starts_with_a_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Dataset, two documents, the master document, prune, cognify: six operations, six gates.
    (One adapter.add makes several fake Cognee calls inside its one gated operation.)"""
    rec = run_build(tmp_path, monkeypatch, None)
    assert rec.gates == 6
    assert rec.events[0] == "GATE"  # nothing reaches Cognee before the first check
    # ABSOLUTE placement (the relative test below compares a run with itself, so it cannot see a
    # gate moved after the call it guards): the first call after each gate is that gate's operation.
    segments = [seg.split(",") for seg in ",".join(rec.events).split("GATE,")[1:]]
    assert all(seg[0] for seg in segments), "a gate guards no call (moved after it?)"
    assert [seg[0] for seg in segments] == [
        "ensure_dataset",  # the dataset
        "ensure_dataset",  # document 1: adapter.add ensures, lists, adds
        "ensure_dataset",  # document 2
        "ensure_dataset",  # the master document
        "item_names",  # prune lists what is stored
        "cognify",
    ]


def test_g02_refusing_at_each_gate_stops_every_write_after_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    full = run_build(tmp_path, monkeypatch, None)
    assert full.gates == 6
    for k in range(1, full.gates + 1):
        refused = run_build(tmp_path, monkeypatch, k)
        cut = [i for i, e in enumerate(full.events) if e == "GATE"][k - 1]
        # up to and including the k-th gate the log is identical; then nothing, not one more call
        assert refused.events == full.events[: cut + 1], f"refused at gate {k}"
        # and the refusal is the last thing that happened: no Cognee call follows the refused gate
        assert refused.events[-1] == "GATE"


def test_g03_a_refusal_at_the_first_gate_means_cognee_is_never_called(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    refused = run_build(tmp_path, monkeypatch, 1)
    assert refused.events == ["GATE"]


class FakeRouted:
    pass


def live_ref(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    seen: list[Any] = []
    monkeypatch.setattr("sbam_workers.fenced.RoutedSessions", FakeRouted)
    monkeypatch.setattr(
        "sbam_workers.fenced.assert_job_run_live", lambda pool, ref: seen.append(ref)
    )
    monkeypatch.setattr(
        "sbam_workers.fenced.activity.info", lambda: SimpleNamespace(workflow_id="wf-1")
    )
    return seen


def test_g04_a_live_run_passes_with_the_runs_own_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = live_ref(monkeypatch)
    tenant, run = uuid.uuid4(), uuid.uuid4()
    fenced.assert_run_live(FakeRouted(), tenant, run)
    assert [(r.tenant_id, r.workflow_id, r.run_id) for r in seen] == [(tenant, "wf-1", str(run))]


def test_g05_a_revoked_run_is_refused_non_retryably(monkeypatch: pytest.MonkeyPatch) -> None:
    from sbam_api.core.job_command import JobRefusedError

    live_ref(monkeypatch)

    def revoked(pool: Any, ref: Any) -> None:
        raise JobRefusedError

    monkeypatch.setattr("sbam_workers.fenced.assert_job_run_live", revoked)
    with pytest.raises(ApplicationError) as err:
        fenced.assert_run_live(FakeRouted(), uuid.uuid4(), uuid.uuid4())
    assert err.value.type == fenced.REFUSED and err.value.non_retryable


@pytest.mark.parametrize("run_id,workflow_id", [(None, "wf-1"), (uuid.uuid4(), "")])
def test_g06_a_missing_run_identity_is_refused(
    monkeypatch: pytest.MonkeyPatch, run_id: Any, workflow_id: str
) -> None:
    live_ref(monkeypatch)
    monkeypatch.setattr(
        "sbam_workers.fenced.activity.info", lambda: SimpleNamespace(workflow_id=workflow_id)
    )
    with pytest.raises(ApplicationError) as err:
        fenced.assert_run_live(FakeRouted(), uuid.uuid4(), run_id)
    assert err.value.type == fenced.REFUSED and err.value.non_retryable


def test_g07_unrouted_dev_passes_but_an_unrouted_deployed_process_refuses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SBAM_ENV", "development")
    fenced.assert_run_live(object(), uuid.uuid4(), uuid.uuid4())  # no run authority exists in dev
    monkeypatch.setenv("SBAM_ENV", "production")
    with pytest.raises(ApplicationError) as err:
        fenced.assert_run_live(object(), uuid.uuid4(), uuid.uuid4())
    assert err.value.type == fenced.REFUSED and err.value.non_retryable
