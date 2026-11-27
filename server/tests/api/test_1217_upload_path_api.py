"""#1217: a folder upload keeps the file's folder path as the document's `archive_path`.

Same stand-ins as test_uploads.py (SQLite, local-disk storage, a fake Temporal client).
"""

import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sbam_api.audit.models import AuditLog
from sbam_api.ingest.models import Document, UploadReservation
from sqlalchemy import select
from test_auth import FDE_A2, TENANT_B, problem
from test_uploads import PDF
from test_uploads import Harness as UploadsHarness

NAME = "01-process-description.md"
DATA = b"# Process\n\nThe marketing process, step by step.\n" * 20


class Harness(UploadsHarness):
    def upload_at(self, path: str | None, data: bytes = DATA, name: str = NAME) -> str:
        extra: dict[str, Any] = {} if path is None else {"path": path}
        body = {"files": [{"name": name, "size": len(data), "mime": "text/markdown", **extra}]}
        res = self.announce(body)
        assert res.status_code == 201, res.text
        token = res.json()["token"]
        decision = self.pre_create(token, name, len(data))
        assert decision.status_code == 200, decision.text
        upload_id: str = decision.json()["ChangeFileInfo"]["ID"]
        self.stage(upload_id, data)
        assert self.post_finish(upload_id, token, len(data)).status_code == 200
        return upload_id

    def listed(self, token: str | None = None) -> Any:
        return self.call("GET", f"/projects/{self.project}/documents", token or self.fde())


@pytest.fixture
def h(tmp_path: Path) -> Iterator[Harness]:
    yield Harness(tmp_path)


def test_1217_t03_a_folder_upload_keeps_its_folder_path(h: Harness) -> None:
    h.upload_at(f"project/marketing/{NAME}")
    h.upload_at(f"project/pfmea/{NAME}", data=DATA + b"pfmea\n")

    with h.sessions() as s:
        paths = sorted(p or "" for p in s.scalars(select(Document.archive_path)))
    assert paths == [f"project/marketing/{NAME}", f"project/pfmea/{NAME}"]
    res = h.listed()
    assert res.status_code == 200, res.text
    items = res.json()["items"]
    assert sorted(d["archive_path"] for d in items) == paths
    assert {d["title"] for d in items} == {NAME}


def test_1217_t03_the_path_is_not_in_the_audit_log_or_the_storage_key(h: Harness) -> None:
    h.upload_at(f"secret-folder/marketing/{NAME}")
    with h.sessions() as s:
        details = [f"{r.before} {r.after}" for r in s.scalars(select(AuditLog))]
    assert details and not any("secret-folder" in d for d in details)
    (version,) = h.versions()
    assert "secret-folder" not in version.storage_key and "marketing" not in version.storage_key


def test_1217_t04_an_upload_without_a_path_keeps_none(h: Harness) -> None:
    h.upload_at(None)
    h.upload("spec.pdf", PDF)
    with h.sessions() as s:
        assert list(s.scalars(select(Document.archive_path))) == [None, None]
    assert [d["archive_path"] for d in h.listed().json()["items"]] == [None, None]


@pytest.mark.parametrize(
    "path",
    [f"/etc/{NAME}", f"../{NAME}", f"C:/x/{NAME}", "a" + chr(92) + NAME, "a" + chr(0) + "/" + NAME],
)
def test_1217_t02_a_bad_path_is_422_and_reserves_nothing(h: Harness, path: str) -> None:
    body = {"files": [{"name": NAME, "size": 10, "mime": "text/markdown", "path": path}]}
    res = h.announce(body)
    problem_body = problem(res, 422, "VALIDATION_ERROR")
    assert [e["path"] for e in problem_body["errors"]] == ["files.0.path"]
    assert path not in res.text  # the untrusted value is not echoed back
    assert h.count(UploadReservation) == 0


def test_1217_t05_another_tenant_or_unassigned_fde_cannot_see_the_path(h: Harness) -> None:
    h.upload_at(f"project/marketing/{NAME}")
    for token in (
        h.realm.token(FDE_A2),
        h.realm.token(uuid.uuid4(), tenant_id=[str(TENANT_B)]),
    ):
        res = h.listed(token)
        problem(res, 404, "NOT_FOUND")
        assert "marketing" not in res.text
