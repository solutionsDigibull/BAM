"""#1235: the admin System Settings table (`/admin/settings`), stored per tenant."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sbam_api.admin_settings import service
from sbam_api.admin_settings.models import TenantSystemSettings
from sbam_api.audit.models import AuditLog
from sbam_contracts.admin_settings import DEFAULT_SYSTEM_SETTINGS
from sqlalchemy import select
from test_auth import FDE_A1, problem
from test_projects import Harness as Base

URL = "/admin/settings"
DEFAULTS = [r.model_dump(mode="json") for r in DEFAULT_SYSTEM_SETTINGS]
TODAY = "27-11-2026"


class Harness(Base):
    def __init__(self, tmp_path: Path) -> None:
        super().__init__(tmp_path)
        TenantSystemSettings.__table__.create(self.sessions.kw["bind"], checkfirst=True)  # type: ignore[attr-defined]

    def put(self, rows: list[Any], version: str | None = '"0"', token: str | None = None) -> Any:
        headers = {} if version is None else {"if-match": version}
        return self.call("PUT", URL, token or self.admin_a(), headers=headers, json={"rows": rows})

    def settings_audit(self) -> list[AuditLog]:
        with self.sessions() as s:
            query = select(AuditLog).where(AuditLog.entity_type == "tenant_system_settings")
            rows = list(s.scalars(query))
            s.expunge_all()
            return rows


@pytest.fixture
def h(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Harness]:
    monkeypatch.setattr(service, "today", lambda: TODAY)
    yield Harness(tmp_path)


def edited(**cells: str) -> list[dict[str, Any]]:
    """The defaults with row SET-05's cells changed."""
    return [{**r, **cells} if r["setting_id"] == "SET-05" else dict(r) for r in DEFAULTS]


def test_1235_t01_a_fresh_tenant_reads_the_eight_default_rows(h: Harness) -> None:
    res = h.call("GET", URL, h.admin_a())
    assert res.status_code == 200, res.text
    assert res.json() == {"rows": DEFAULTS, "is_default": True}
    assert [r["setting"] for r in res.json()["rows"]][:2] == ["Instance name", "Environment"]
    assert res.headers["etag"] == '"0"'


def test_1235_t02_save_stamps_new_and_changed_rows_only(h: Harness) -> None:
    rows = [*edited(value="15 min"), {"id": "row-new", "setting": "Locale", "value": "en-IN"}]
    res = h.put(rows)
    assert res.status_code == 200, res.text
    got = {r["id"]: r for r in res.json()["rows"]}
    assert got["seed-set-05"]["value"] == "15 min" and got["seed-set-05"]["updated"] == TODAY
    assert got["row-new"]["updated"] == TODAY
    assert got["seed-set-01"]["updated"] == "28-10-2026"  # unchanged: keeps its date
    assert res.json()["is_default"] is False and res.headers["etag"] == '"1"'
    again = h.call("GET", URL, h.admin_a()).json()
    assert again["rows"] == res.json()["rows"]


def test_1235_t02_a_row_left_out_is_deleted_and_the_client_date_is_ignored(h: Harness) -> None:
    rows = [{**r, "updated": "01-01-1999"} for r in DEFAULTS if r["setting_id"] != "SET-08"]
    res = h.put(rows)
    assert res.status_code == 200, res.text
    assert "SET-08" not in [r["setting_id"] for r in res.json()["rows"]]
    assert all(r["updated"] == "28-10-2026" for r in res.json()["rows"])


def test_1235_t03_a_write_needs_if_match_and_a_stale_one_is_412(h: Harness) -> None:
    problem(h.put(edited(value="5 min"), version=None), 428, "PRECONDITION_REQUIRED")
    problem(h.put(edited(value="5 min"), version='"7"'), 412, "PRECONDITION_FAILED")
    assert h.put(edited(value="5 min")).status_code == 200
    problem(h.put(edited(value="6 min"), version='"0"'), 412, "PRECONDITION_FAILED")


def test_1235_t04_an_fde_is_refused(h: Harness) -> None:
    fde = h.realm.token(FDE_A1, realm_access={"roles": ["sbam-fde"]})
    problem(h.call("GET", URL, fde), 403, "WRONG_PORTAL")
    problem(h.put(DEFAULTS, token=fde), 403, "WRONG_PORTAL")


def test_1235_t04_each_tenant_has_its_own_table(h: Harness) -> None:
    assert h.put(edited(value="5 min")).status_code == 200
    other = h.call("GET", URL, h.admin_b()).json()
    assert other == {"rows": DEFAULTS, "is_default": True}  # B never sees A's rows


def test_1235_t05_a_save_is_audited_with_before_and_after(h: Harness) -> None:
    assert h.put(edited(value="5 min")).status_code == 200
    [entry] = h.settings_audit()
    assert entry.action == "SYSTEM_SETTINGS_UPDATED"
    assert entry.before is None
    assert entry.after is not None and len(entry.after["rows"]) == 8
    assert h.put(edited(value="5 min"), version='"1"').status_code == 200  # same rows
    assert len(h.settings_audit()) == 1  # nothing changed, nothing written


@pytest.mark.parametrize(
    "bad",
    [
        [{"id": "x", "extra": "no"}],
        [{"id": "has space"}],
        [{"id": "x", "value": "v" * 2001}],
        [{"id": f"r{i}"} for i in range(201)],
        [{"id": "t", "setting": "Session timeout", "value": "abc"}],
        [{"id": "t", "setting": "session timeout", "value": ""}],
        [{"id": "t", "setting": "Session timeout", "value": "0 min"}],
        [{"id": "t", "setting": "Session timeout", "value": "25 h"}],
    ],
    ids=[
        "extra-field",
        "bad-row-id",
        "value-too-long",
        "too-many-rows",
        "session-timeout-text",
        "session-timeout-empty",
        "session-timeout-zero",
        "session-timeout-over-a-day",
    ],
)
def test_1235_invalid_rows_are_422(h: Harness, bad: list[Any]) -> None:
    problem(h.put(bad), 422, "VALIDATION_ERROR")
