"""#979 (spike #885): a rebuild cognifies only new or changed items, and says how many it skipped.

Cognee's own skip (per-item `pipeline_status`, `incremental_loading=True`) is pinned by the explicit
argument (t01) and made visible by the `cognify items` log line (t06). The part SBAM controls, which
keys a build adds and prunes and when it resets the dataset, is pinned over the fake (t02-t05).
"""

import asyncio
import logging
import uuid
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import cognee
import knowledge_db
import pytest
from cognee.modules.pipelines.models.PipelineRunInfo import (
    PipelineRunAlreadyCompleted,
    PipelineRunCompleted,
    PipelineRunErrored,
)
from knowledge_db import World
from sbam_api.ingest.models import DocumentVersion
from sbam_api.storage.base import Kind, StorageScope
from sbam_contracts.knowledge import ItemSource, KnowledgeItem
from sbam_contracts.state_machines import DocumentVersionState
from sbam_workers.knowledge import build, cognee_backend
from sbam_workers.knowledge.cognee_adapter import ItemCounts, Principal
from sbam_workers.knowledge.cognee_backend import item_counts

WHO = Principal(email="p-1@projects.sbam.example.com", password="-")  # noqa: S106 - a test value
DATASET_ID = uuid.uuid4()


class ByContent(knowledge_db.Cognee):
    """Cognee's identity rule: bytes already in the dataset under another name are the same item,
    renamed in place, and keep their cognified status (spike #885 §1)."""

    async def add(self, who: Principal, dataset: str, name: str, data: bytes) -> None:
        items = self._ds(who, dataset)
        same = next((k for k, v in items.items() if v == data and k != name), None)
        if same is None:
            await super().add(who, dataset, name, data)
            return
        self._call("add")
        items[name] = items.pop(same)
        done = self.cognified.get((who.email, dataset), set())
        if same in done:
            done.discard(same)
            done.add(name)


@pytest.fixture
def w(tmp_path: Path) -> Iterator[World]:
    yield World(tmp_path)


def keys_of(w: World) -> set[str]:
    return {name for data in w.cognee.data.values() for name in data}


def replace_version(w: World, version_id: uuid.UUID) -> None:
    with w.sessions() as s:
        row = s.get(DocumentVersion, version_id)
        assert row is not None
        row.state = DocumentVersionState.DELETED.value
        s.commit()


def cognify_counts(caplog: pytest.LogCaptureFixture) -> list[tuple[int, int]]:
    return [
        (r.processed, r.skipped)  # type: ignore[attr-defined]
        for r in caplog.records
        if r.getMessage() == "cognify items"
    ]


def test_e885_t01_cognify_passes_incremental_loading(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    async def fake_cognify(**kwargs: Any) -> dict[Any, Any]:
        seen.update(kwargs)
        return {}

    async def dataset(who: Principal, name: str, permission: str = "read") -> Any:
        return SimpleNamespace(id=DATASET_ID)

    async def user(who: Principal) -> Any:
        return "user"

    monkeypatch.setattr(cognee, "cognify", fake_cognify)
    library = cognee_backend.CogneeLibrary()
    monkeypatch.setattr(library, "_dataset", dataset)
    monkeypatch.setattr(library, "_user", user)
    assert asyncio.run(library.cognify(WHO, "sbam_t_p")) == ItemCounts(0, 0)
    assert seen["incremental_loading"] is True
    assert seen["datasets"] == ["sbam_t_p"]


def test_e885_t02_unchanged_rebuild_adds_and_prunes_nothing(
    w: World, caplog: pytest.LogCaptureFixture
) -> None:
    w.docs("RFQ ZEBRA-7731", "BOM for PCBA")
    w.build_all(w.run_input())
    before, calls = keys_of(w), len(w.cognee.calls)
    caplog.set_level(logging.INFO, "sbam_workers.knowledge.cognee")
    caplog.clear()
    w.build_all(w.run_input())
    again = w.cognee.calls[calls:]
    assert "add" not in again and "remove" not in again and "delete_dataset" not in again
    assert keys_of(w) == before
    assert cognify_counts(caplog) == [(0, 2)]  # nothing to cognify: no LLM call


def test_e885_t03_replaced_document_prunes_only_old_key(
    w: World, caplog: pytest.LogCaptureFixture
) -> None:
    old, _ = w.docs("Spec revision A", "BOM for PCBA")
    w.build_all(w.run_input())
    before, calls = keys_of(w), len(w.cognee.calls)
    replace_version(w, old)
    (new,) = w.docs("Spec revision B")
    caplog.set_level(logging.INFO, "sbam_workers.knowledge.cognee")
    caplog.clear()
    w.build_all(w.run_input())
    after = keys_of(w)
    assert {k.rsplit("_", 1)[0] for k in before - after} == {str(old)}
    assert {k.rsplit("_", 1)[0] for k in after - before} == {str(new)}
    assert w.cognee.calls[calls:].count("add") == 1
    assert w.cognee.calls[calls:].count("remove") == 1
    assert cognify_counts(caplog) == [(1, 1)]  # only the new version is cognified


def test_e885_t04_new_masters_snapshot_same_bytes_not_pruned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(knowledge_db, "Cognee", ByContent)
    w = World(tmp_path)
    w.docs("RFQ ZEBRA-7731")
    jsonl = b'{"node_id":"ORG-1","node_type":"ORGANIZATION"}\n'  # deterministic export bytes
    stored = w.storage.put(jsonl, StorageScope(knowledge_db.TENANT, w.project), Kind.DERIVED, "x")
    real = build._pin_masters

    def pin(*args: Any) -> tuple[KnowledgeItem, int, list[KnowledgeItem]]:
        _, _, documents = real(*args)
        snapshot = KnowledgeItem(  # a new snapshot every build, the same bytes
            source=ItemSource.MASTERS,
            source_id=uuid.uuid4(),
            sha256=stored.sha256,
            storage_key=stored.storage_key,
        )
        return snapshot, 1, documents

    monkeypatch.setattr(build, "_pin_masters", pin)
    w.build_all(w.run_input())
    (dataset,) = w.cognee.data.values()
    first = next(k for k, v in dataset.items() if v == jsonl)
    calls = len(w.cognee.calls)
    caplog.set_level(logging.INFO, "sbam_workers.knowledge.cognee")
    caplog.clear()
    w.build_all(w.run_input())
    second = next(k for k, v in dataset.items() if v == jsonl)
    assert second != first  # renamed to the new snapshot's key, the same item
    assert "remove" not in w.cognee.calls[calls:]  # added before the prune, so it is kept
    assert cognify_counts(caplog) == [(0, 2)]  # and not cognified again


def test_e885_t05_fingerprint_change_resets_dataset(
    w: World, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    w.docs("RFQ ZEBRA-7731", "BOM for PCBA")
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    w.build_all(w.run_input())
    w.build_all(w.run_input())
    assert "delete_dataset" not in w.cognee.calls  # same models: never a full reset
    monkeypatch.setenv("LLM_PROVIDER", "bifrost")
    caplog.set_level(logging.INFO, "sbam_workers.knowledge.cognee")
    caplog.clear()
    w.build_all(w.run_input())
    assert w.cognee.calls.count("delete_dataset") == 1
    assert cognify_counts(caplog) == [(2, 0)]  # the reset rebuilds everything, once


def test_e885_t06_skipped_processed_counts_logged(
    w: World, caplog: pytest.LogCaptureFixture
) -> None:
    def run(info: type[Any]) -> dict[str, Any]:
        return {
            "run_info": info(
                pipeline_run_id=uuid.uuid4(), dataset_id=DATASET_ID, dataset_name="sbam_t_p"
            ),
            "data_id": uuid.uuid4(),
        }

    done = PipelineRunCompleted(
        pipeline_run_id=uuid.uuid4(),
        dataset_id=DATASET_ID,
        dataset_name="sbam_t_p",
        data_ingestion_info=[
            run(PipelineRunCompleted),
            run(PipelineRunAlreadyCompleted),
            run(PipelineRunAlreadyCompleted),
            run(PipelineRunErrored),  # neither: an errored item raises in cognify anyway
        ],
    )
    assert item_counts({DATASET_ID: done}) == ItemCounts(processed=1, skipped=2)
    assert item_counts(done) == ItemCounts(1, 2)  # a bare run info, as Cognee may return
    assert item_counts({}) == ItemCounts(0, 0)

    w.docs("RFQ ZEBRA-7731")
    inp = w.run_input()
    caplog.set_level(logging.INFO, "sbam_workers.knowledge.cognee")
    caplog.clear()
    w.build(inp)
    (record,) = [r for r in caplog.records if r.getMessage() == "cognify items"]
    assert (record.processed, record.skipped) == (1, 0)  # type: ignore[attr-defined]
    assert record.tenant_id == str(knowledge_db.TENANT)  # type: ignore[attr-defined]
    assert record.project_id == str(w.project)  # type: ignore[attr-defined]
    assert record.correlation_id == inp.correlation_id  # type: ignore[attr-defined]
