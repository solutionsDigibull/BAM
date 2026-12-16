"""R-F2-001: routing-ON / required joined commands / deployed envs always enforce sessions; `off`
refuses to start."""

from pathlib import Path
from typing import Any

from sbam_api.core.settings import Settings, load_settings
from sbam_api.main import session_enforcement_required


def _s(**kw: Any) -> Settings:
    base = {
        "database_url": "postgresql://sbam@127.0.0.1:1/sbam",
        "storage_root": Path("."),
        "temporal_host": "127.0.0.1:1",
        "keycloak_issuer": "http://127.0.0.1:1/realms/sbam",
        "keycloak_audience": "sbam-api",
        "db_routing": "off",
        "joined_commands": "off",
        "session_enforcement": "auto",
        "sbam_env": "development",
    }
    return load_settings(_env_file=None, **{**base, **kw})


def test_dev_defaults_do_not_force_enforcement() -> None:
    assert session_enforcement_required(_s()) is False


def test_routing_on_forces_enforcement_even_with_auto() -> None:
    assert session_enforcement_required(_s(db_routing="on", session_enforcement="auto")) is True


def test_routing_on_with_explicit_off_is_still_required() -> None:
    assert session_enforcement_required(_s(db_routing="on", session_enforcement="off")) is True


def test_required_joined_commands_and_deployed_env_force_enforcement() -> None:
    assert session_enforcement_required(_s(joined_commands="required")) is True
    # Exercise this pure policy helper without invoking unrelated production startup validation.
    deployed = Settings.model_construct(
        db_routing="off",
        joined_commands="off",
        session_enforcement="auto",
        sbam_env="production",
    )
    assert session_enforcement_required(deployed) is True
