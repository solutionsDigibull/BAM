"""Approval refuses a SOW whose source documents are gone (P1: no stale-source approval).

A SOW draft is grounded on one knowledge version, i.e. on the documents added to it. If one of those
documents is deleted afterwards, approving the draft would build a Workflow from text that is no
longer in the project. The approval now re-reads the sources under the `sows` lock: a deleted or
purged ADDED source is a 409 SOW_STALE ("sources are gone") and nothing is approved or signalled.
"""

import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from sbam_api.ingest.models import DocumentVersion
from sbam_api.knowledge.models import KnowledgeSource
from sbam_api.sow.models import SowVersion
from sqlalchemy import select, update
from test_auth import TENANT_A
from test_sow_approve_api import Harness


@pytest.fixture
def h(tmp_path: Path) -> Iterator[Harness]:
    harness = Harness(tmp_path)
    # The graph harness builds a READY knowledge version without its source rows; a real build
    # records one per document (`knowledge.build._record`). Seed that row for the SOW's document.
    with harness.sessions() as s:
        s.add(
            KnowledgeSource(
                tenant_id=TENANT_A,
                project_id=uuid.UUID(harness.project),
                knowledge_version_id=harness.kv,
                document_version_id=harness.dvid,
                sha256="0" * 64,
                status="ADDED",
            )
        )
        s.commit()
    yield harness


def set_state(h: Harness, state: str) -> None:
    with h.sessions() as s:
        s.execute(update(DocumentVersion).where(DocumentVersion.id == h.dvid).values(state=state))
        s.commit()


def assert_untouched(h: Harness) -> None:
    assert h.row().state == "GENERATED" and h.pipeline.signals == [] and h.approvals() == []


def test_s01_a_deleted_source_blocks_the_approval_and_nothing_happens(h: Harness) -> None:
    set_state(h, "DELETED")
    res = h.approve(h.sha())
    assert res.status_code == 409, res.text
    body = res.json()
    assert body["code"] == "SOW_STALE" and "sources are gone" in body["title"].lower()
    assert_untouched(h)


def test_s02_a_purged_source_blocks_too(h: Harness) -> None:
    set_state(h, "PURGED")
    assert h.approve(h.sha()).status_code == 409
    assert_untouched(h)


def test_s03_a_restored_source_clears_it_the_block_is_not_sticky(h: Harness) -> None:
    set_state(h, "DELETED")
    assert h.approve(h.sha()).status_code == 409
    set_state(h, "PARSED")  # restored within the retention window
    assert h.approve(h.sha()).status_code == 200


def test_s04_a_source_that_never_grounded_anything_does_not_block(h: Harness) -> None:
    """A document that FAILED to be added to the knowledge version never fed the SOW."""
    with h.sessions() as s:
        s.execute(
            update(KnowledgeSource)
            .where(KnowledgeSource.document_version_id == h.dvid)
            .values(status="FAILED", reason="x")
        )
        s.commit()
    set_state(h, "DELETED")
    assert h.approve(h.sha()).status_code == 200


def test_s05_live_sources_approve_as_before(h: Harness) -> None:
    res = h.approve(h.sha())
    assert res.status_code == 200 and h.row().state == "APPROVED"


def test_s06_an_already_approved_version_is_not_retroactively_refused(h: Harness) -> None:
    """The approval happened while the sources were live: approving again (the redelivery path,
    same hash) still answers 200 even though a source was deleted afterwards."""
    sha = h.sha()
    assert h.approve(sha).status_code == 200
    set_state(h, "DELETED")
    assert h.approve(sha).status_code == 200


def test_s07_the_check_only_reads_this_versions_own_sources(h: Harness) -> None:
    """Deleting some OTHER document of the project does not block this SOW."""
    other, _ = h.document("An unrelated document the SOW was not built from.")
    with h.sessions() as s:
        s.execute(
            update(DocumentVersion).where(DocumentVersion.id == other).values(state="DELETED")
        )
        s.commit()
    assert h.approve(h.sha()).status_code == 200
    with h.sessions() as s:
        assert s.scalars(select(SowVersion.state)).all() == ["APPROVED"]


# --- the SOW view says it before approval does (`sources_changed`) -------------------------------


def overview(h: Harness) -> dict[str, object]:
    res = h.call("GET", f"/projects/{h.project}/sow", h.fde())
    assert res.status_code == 200, res.text
    body: dict[str, object] = res.json()
    return body


def test_s08_live_sources_the_overview_flags_nothing(h: Harness) -> None:
    assert overview(h)["sources_changed"] == []


def test_s09_a_deleted_source_is_listed_by_the_overview_and_approval_agrees(h: Harness) -> None:
    set_state(h, "DELETED")
    assert overview(h)["sources_changed"] == [str(h.dvid)]
    assert h.approve(h.sha()).status_code == 409  # the same read: they cannot disagree


def test_s10_a_restored_source_clears_the_flag(h: Harness) -> None:
    set_state(h, "PURGED")
    assert overview(h)["sources_changed"] == [str(h.dvid)]
    set_state(h, "PARSED")
    assert overview(h)["sources_changed"] == []


def test_s11_a_source_that_never_grounded_anything_is_not_flagged(h: Harness) -> None:
    with h.sessions() as s:
        s.execute(
            update(KnowledgeSource)
            .where(KnowledgeSource.document_version_id == h.dvid)
            .values(status="FAILED", reason="x")
        )
        s.commit()
    set_state(h, "DELETED")
    assert overview(h)["sources_changed"] == []


def test_s12_the_overview_never_writes(h: Harness) -> None:
    set_state(h, "DELETED")
    overview(h)
    assert_untouched(h)
