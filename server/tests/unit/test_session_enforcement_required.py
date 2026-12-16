"""R-F2-001: routing-ON / required joined commands / deployed envs always enforce sessions; `off`
refuses to start."""

from typing import Any

from sbam_api.core.settings import Settings
from sbam_api.main import session_enforcement_required


def _s(**kw: Any) -> Settings:
    base = {
        "db_routing": "off",
        "joined_commands": "off",
        "session_enforcement": "auto",
        "sbam_env": "development",
    }
    return Settings(**{**base, **kw})


def test_dev_defaults_do_not_force_enforcement() -> None:
    assert session_enforcement_required(_s()) is False


def test_routing_on_forces_enforcement_even_with_auto() -> None:
    assert session_enforcement_required(_s(db_routing="on", session_enforcement="auto")) is True


def test_routing_on_with_explicit_off_is_still_required() -> None:
    assert session_enforcement_required(_s(db_routing="on", session_enforcement="off")) is True


def test_required_joined_commands_and_deployed_env_force_enforcement() -> None:
    assert session_enforcement_required(_s(joined_commands="required")) is True
    assert session_enforcement_required(_s(sbam_env="production")) is True
