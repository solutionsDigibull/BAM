"""#1479 (DIG-36, AMS-IO-06): an unchanged export imports back with nothing to update.

A version saved before a payload field existed (`review_date` on rules, `bullm_badge` on tooling)
lacks that key, while the workbook row carries its default. The import compared raw JSON, so the
untouched export said "Rules 1 Updated, Tooling 1 Updated" and Apply would write new versions.
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import test_projects
from sbam_api.masters import exporter, importer
from sbam_api.masters.models import MasterEntry, MasterEntryVersion
from sbam_contracts.masters_workbook import parse_workbook
from sqlalchemy import select
from test_masters_api import MastersHarness, engine_with_masters

OLDER = {"RULES": "review_date", "TOOLING": "bullm_badge"}  # fields added after the first saves


@pytest.fixture
def h(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[MastersHarness]:
    monkeypatch.setattr(test_projects, "sqlite_engine", engine_with_masters)
    yield MastersHarness(tmp_path)


def saved_by_an_older_build(h: MastersHarness) -> dict[str, str]:
    """Load the samples, then give one rule and one tool a current version without the newer key
    (versions are append-only, so as a new version, as an older build would have left it)."""
    assert h.call("POST", "/admin/masters/samples", h.admin_a()).status_code == 200
    older: dict[str, str] = {}
    with h.sessions() as s:
        for master_type, key in OLDER.items():
            query = select(MasterEntry).where(MasterEntry.master_type == master_type)
            entry = s.scalars(query.order_by(MasterEntry.id)).first()
            assert entry is not None
            version = s.scalars(
                select(MasterEntryVersion).where(
                    MasterEntryVersion.entry_id == entry.id,
                    MasterEntryVersion.version == entry.current_version,
                )
            ).one()
            payload = {k: v for k, v in version.payload.items() if k != key}
            s.add(
                MasterEntryVersion(
                    tenant_id=entry.tenant_id,
                    entry_id=entry.id,
                    version=entry.current_version + 1,
                    payload=payload,
                    created_by="older-build",
                )
            )
            entry.current_version += 1
            older[master_type] = entry.stable_id
        s.commit()
    return older


def preview(h: MastersHarness, data: bytes, write: bool = False) -> dict[str, Any]:
    parsed = parse_workbook(importer._read("export.xlsx", data))
    assert parsed.errors == []
    with h.sessions() as s:
        tabs = importer._apply(s, h.user(), parsed.rows, None, write)
        if write:
            s.commit()
    return {t.name: t for t in tabs}


def versions(h: MastersHarness) -> int:
    """Versions of the five tenant masters (a first import also copies the 43 frozen Filetype
    rows into the tenant, by design: E3.3 T01/T06)."""
    query = (
        select(MasterEntryVersion)
        .join(MasterEntry, MasterEntry.id == MasterEntryVersion.entry_id)
        .where(MasterEntry.master_type != "FILETYPE")
    )
    with h.sessions() as s:
        return len(s.scalars(query).all())


def export(h: MastersHarness) -> bytes:
    with h.sessions() as s:
        _, data = exporter.export(s, h.user(), None)
    return data


def test_1479_t01_an_unchanged_export_has_nothing_to_update(h: MastersHarness) -> None:
    saved_by_an_older_build(h)
    data = export(h)
    tabs = preview(h, data)
    for name in ("Organization", "Rules", "Agents", "Skills", "Tooling"):
        assert (tabs[name].created, tabs[name].updated) == (0, 0), name
    before = versions(h)
    preview(h, data, write=True)
    assert versions(h) == before  # Apply writes no version for an untouched row


def test_1479_t02_a_real_change_in_the_same_rows_is_still_updated(h: MastersHarness) -> None:
    older = saved_by_an_older_build(h)
    data = export(h)
    parsed = parse_workbook(importer._read("export.xlsx", data))
    rows = [
        (
            r.model_copy(
                update={"payload": r.payload.model_copy(update={"skill_ref": "SK-CHANGED"})}
            )
            if r.identity.stable_id == older["RULES"]
            else r
        )
        for r in parsed.rows
    ]
    with h.sessions() as s:
        tabs = {t.name: t for t in importer._apply(s, h.user(), rows, None, False)}
    assert tabs["Rules"].updated == 1 and tabs["Tooling"].updated == 0
