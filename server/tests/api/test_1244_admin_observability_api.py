"""#1244: `GET /admin/observability`, BAM's signals and the tenant's LLM usage (read-only)."""

from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from sbam_api.core.settings import Settings
from sbam_api.llm.models import LlmCall
from sbam_api.observability.router import signals
from test_auth import FDE_A1, problem
from test_projects import Harness


@pytest.fixture
def h(tmp_path: Path) -> Iterator[Harness]:
    world = Harness(tmp_path)
    LlmCall.__table__.create(world.sessions.kw["bind"], checkfirst=True)  # type: ignore[attr-defined]
    yield world


def settings(**over: object) -> Settings:
    """Only what `signals` reads."""
    base = {
        "otel_exporter_otlp_endpoint": None,
        "otel_service_name": "sbam-api",
        "log_level": "INFO",
        "posthog_api_key": None,
    }
    return cast(Settings, SimpleNamespace(**{**base, **over}))


def test_1244_t01_the_signals_follow_the_live_configuration() -> None:
    off = signals(settings(), [], "27-11-2026")
    by_name = {r.signal: r for r in off}
    assert by_name["Distributed tracing"].status == "Off"
    assert by_name["Product analytics"].status == "Off"
    assert by_name["Audit log"].status == "Enabled"
    assert [r.id for r in off] == [f"OBS-0{i}" for i in range(1, 7)]
    on = signals(settings(otel_exporter_otlp_endpoint="http://otel:4318"), [], "27-11-2026")
    assert {r.signal: r for r in on}["Distributed tracing"].status == "Enabled"


def test_1244_t02_one_usage_row_per_task_slot() -> None:
    usage = [
        ("sbam-sow", 3, 1, 1200, 300, Decimal("0.0123")),
        ("sbam-embed", 2, 0, 50, 0, Decimal("0")),
    ]
    rows = signals(settings(), usage, "27-11-2026")
    sow = rows[6]
    assert sow.signal == "Token usage · sbam-sow" and sow.id == "OBS-07"
    assert sow.configuration == "3 calls (1 failed) · 1,500 tokens (1,200 in, 300 out) · $0.0123"
    assert sow.scope == "This workspace" and len(rows) == 8


def test_1244_t03_an_admin_reads_it_and_an_fde_is_refused(h: Harness) -> None:
    res = h.call("GET", "/admin/observability", h.admin_a())
    assert res.status_code == 200, res.text
    assert res.json()["rows"][0]["signal"] == "Distributed tracing"
    fde = h.realm.token(FDE_A1, realm_access={"roles": ["sbam-fde"]})
    problem(h.call("GET", "/admin/observability", fde), 403, "WRONG_PORTAL")
