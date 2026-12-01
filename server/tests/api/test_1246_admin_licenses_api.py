"""#1246: the admin License & Payments table (`/admin/licenses`), stored per tenant."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sbam_api.admin_licenses.models import TenantLicenses
from sbam_api.audit.models import AuditLog
from sbam_contracts.admin_licenses import DEFAULT_LICENSES
from sqlalchemy import select
from test_auth import FDE_A1, problem
from test_projects import Harness as Base

URL = "/admin/licenses"
DEFAULTS = [r.model_dump(mode="json") for r in DEFAULT_LICENSES]


class Harness(Base):
    def __init__(self, tmp_path: Path) -> None:
        super().__init__(tmp_path)
        TenantLicenses.__table__.create(self.sessions.kw["bind"], checkfirst=True)  # type: ignore[attr-defined]

    def put(self, rows: list[Any], version: str | None = '"0"', token: str | None = None) -> Any:
        headers = {} if version is None else {"if-match": version}
        return self.call("PUT", URL, token or self.admin_a(), headers=headers, json={"rows": rows})

    def licenses_audit(self) -> list[AuditLog]:
        with self.sessions() as s:
            query = select(AuditLog).where(AuditLog.entity_type == "tenant_licenses")
            rows = list(s.scalars(query))
            s.expunge_all()
            return rows


@pytest.fixture
def h(tmp_path: Path) -> Iterator[Harness]:
    yield Harness(tmp_path)


def test_1246_t01_a_fresh_tenant_reads_the_five_default_rows(h: Harness) -> None:
    res = h.call("GET", URL, h.admin_a())
    assert res.status_code == 200, res.text
    assert res.json() == {"rows": DEFAULTS, "is_default": True}
    assert [r["plan"] for r in res.json()["rows"]][:2] == ["Anthropic Team", "OpenAI Business"]
    assert res.headers["etag"] == '"0"'


def test_1246_t02_save_replaces_every_row(h: Harness) -> None:
    rows = [*DEFAULTS[:2], {"id": "row-new", "license_id": "LIC-06", "plan": "Slack Pro"}]
    res = h.put(rows)
    assert res.status_code == 200, res.text
    assert [r["plan"] for r in res.json()["rows"]] == [
        "Anthropic Team",
        "OpenAI Business",
        "Slack Pro",
    ]
    assert res.json()["is_default"] is False and res.headers["etag"] == '"1"'
    assert h.call("GET", URL, h.admin_a()).json()["rows"] == res.json()["rows"]


def test_1246_t03_a_write_needs_if_match_and_a_stale_one_is_412(h: Harness) -> None:
    problem(h.put(DEFAULTS, version=None), 428, "PRECONDITION_REQUIRED")
    problem(h.put(DEFAULTS, version='"7"'), 412, "PRECONDITION_FAILED")
    assert h.put(DEFAULTS[:1]).status_code == 200
    problem(h.put(DEFAULTS[:2], version='"0"'), 412, "PRECONDITION_FAILED")


def test_1246_t04_an_fde_is_refused_and_tenants_are_apart(h: Harness) -> None:
    fde = h.realm.token(FDE_A1, realm_access={"roles": ["sbam-fde"]})
    problem(h.call("GET", URL, fde), 403, "WRONG_PORTAL")
    assert h.put(DEFAULTS[:1]).status_code == 200
    assert h.call("GET", URL, h.admin_b()).json() == {"rows": DEFAULTS, "is_default": True}


def test_1246_t05_a_save_is_audited_with_before_and_after(h: Harness) -> None:
    assert h.put(DEFAULTS[:1]).status_code == 200
    [entry] = h.licenses_audit()
    assert entry.action == "LICENSES_UPDATED" and entry.before is None
    assert entry.after is not None and len(entry.after["rows"]) == 1
    assert h.put(DEFAULTS[:1], version='"1"').status_code == 200  # the same rows
    assert len(h.licenses_audit()) == 1


@pytest.mark.parametrize(
    "bad",
    [[{"id": "x", "extra": "no"}], [{"id": "bad id"}], [{"id": f"r{i}"} for i in range(201)]],
    ids=["extra-field", "bad-row-id", "too-many-rows"],
)
def test_1246_invalid_rows_are_422(h: Harness, bad: list[Any]) -> None:
    problem(h.put(bad), 422, "VALIDATION_ERROR")
