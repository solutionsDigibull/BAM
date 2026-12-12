"""A3: a deployed environment refuses to start without per-tenant database routing (no override)."""

from pathlib import Path

import pytest
from sbam_api.core.settings import SettingsError
from test_core_app import make_settings


@pytest.mark.parametrize("routing", ["off", "shadow"])
@pytest.mark.parametrize("env", ["production", "staging"])
def test_a3_deployed_refuses_non_routed_modes(tmp_path: Path, env: str, routing: str) -> None:
    with pytest.raises(Exception, match="not allowed in a deployed environment") as caught:
        make_settings(tmp_path, sbam_env=env, db_routing=routing)
    assert "DB_ROUTING" in str(caught.value)


def test_a3_deployed_accepts_routing_on_and_development_keeps_off(tmp_path: Path) -> None:
    make_settings(tmp_path, sbam_env="development", db_routing="off")
    make_settings(tmp_path, sbam_env="development", db_routing="shadow")
    try:
        make_settings(tmp_path, sbam_env="production", db_routing="on")
    except SettingsError as exc:  # other deployed-only requirements may refuse; routing must not be the reason
        assert "DB_ROUTING" not in str(exc)
