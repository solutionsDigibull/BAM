"""Principal binding renewal policy (scripts/routing/renew_principals.py): pure planning, no database."""

import importlib.util
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "routing" / "renew_principals.py"
spec = importlib.util.spec_from_file_location("renew_principals", SCRIPT)
assert spec and spec.loader
renew = importlib.util.module_from_spec(spec)
sys.modules["renew_principals"] = renew
spec.loader.exec_module(renew)

NOW = datetime(2026, 12, 18, 8, 0, tzinfo=UTC)
WINDOW = timedelta(days=7)
T = "6a1f3e2c-0b7d-4c55-9a51-1c2f0a7e4b11"


def row(gen: int, until: datetime, state: str = "ACTIVE", purpose: str = "read") -> object:
    return renew.Row(1000 + gen, f"bt_x_r{gen}", T, gen, purpose, state, until)


def test_expired_binding_is_renewed_with_the_next_generation_and_the_old_one_retired() -> None:
    plan = renew.plan_renewals([row(1, NOW - timedelta(days=2))], NOW, WINDOW)
    assert [(p.purpose, p.next_generation, [r.generation for r in p.retire]) for p in plan] == [("read", 2, [1])]
    assert "expired" in plan[0].reason


def test_binding_inside_the_window_is_renewed_before_it_expires() -> None:
    plan = renew.plan_renewals([row(3, NOW + timedelta(days=3))], NOW, WINDOW)
    assert plan and plan[0].next_generation == 4 and "expires" in plan[0].reason


def test_a_binding_with_time_left_is_left_alone_so_the_job_is_idempotent() -> None:
    assert renew.plan_renewals([row(2, NOW + timedelta(days=20))], NOW, WINDOW) == []
    # after a renewal, an older retired generation never triggers another one
    rows = [row(1, NOW - timedelta(days=2), "RETIRED"), row(2, NOW + timedelta(days=29))]
    assert renew.plan_renewals(rows, NOW, WINDOW) == []


def test_the_next_generation_is_above_every_existing_one_including_retired() -> None:
    rows = [row(1, NOW - timedelta(days=9), "RETIRED"), row(2, NOW - timedelta(days=1))]
    assert renew.plan_renewals(rows, NOW, WINDOW)[0].next_generation == 3


def test_purposes_are_planned_independently_and_alerts_name_tenant_and_purpose() -> None:
    rows = [row(1, NOW - timedelta(days=1), purpose="read"), row(1, NOW + timedelta(days=25), purpose="job")]
    plan = renew.plan_renewals(rows, NOW, WINDOW)
    assert [p.purpose for p in plan] == ["read"]
    line = renew.alert_lines(plan)[0]
    assert line.startswith("ALERT") and T in line and "read" in line


def test_routing_update_publishes_new_logins_before_dropping_retired_ones(tmp_path: Path) -> None:
    (tmp_path / "secrets").mkdir()
    cfg = {"secrets_dir": str(tmp_path / "secrets"), "bindings": [{"login": "old", "generation": 1}]}
    (tmp_path / "routing.json").write_text(json.dumps(cfg))
    new = SimpleNamespace(
        tenant_id=T, login="new", database="sbam", credential_generation=2, purpose=SimpleNamespace(value="read")
    )
    renew.update_routing(tmp_path, [(new, "pw")], set())
    assert {b["login"] for b in json.loads((tmp_path / "routing.json").read_text())["bindings"]} == {"old", "new"}
    assert (tmp_path / "secrets" / "new").stat().st_mode & 0o777 == 0o600
    renew.update_routing(tmp_path, [], {"old"})
    assert [b["login"] for b in json.loads((tmp_path / "routing.json").read_text())["bindings"]] == ["new"]


def test_a_superseded_active_generation_is_planned_for_retirement_only() -> None:
    """After an interrupted run: generation 2 is issued and valid, generation 1 is still ACTIVE. Nothing is issued."""
    rows = [row(1, NOW - timedelta(days=1)), row(2, NOW + timedelta(days=29))]
    plan = renew.plan_renewals(rows, NOW, WINDOW)
    assert len(plan) == 1 and plan[0].next_generation is None
    assert [r.generation for r in plan[0].retire] == [1]
