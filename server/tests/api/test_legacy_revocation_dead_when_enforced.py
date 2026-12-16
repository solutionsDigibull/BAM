"""Authority writer `identity/revocation.py::SqlSessionRevocations.revoke` is EXEMPT because it is
dead code in the enforced configuration: `default_auth` installs `NoRevocations` whenever the
central session gate is on, and the boot refuses `session_enforcement=off` under db_routing=on /
joined_commands=required / a deployed environment. This pins both halves of that precondition."""

from pathlib import Path

import pytest
from fastapi import FastAPI
from sbam_api.core.auth import NoRevocations
from sbam_api.identity.revocation import SqlSessionRevocations
from sbam_api.main import default_auth
from test_core_app import make_settings


def _auth(tmp_path: Path, **overrides: object):  # type: ignore[no-untyped-def]
    app = FastAPI()
    return default_auth(app, make_settings(tmp_path, **overrides))


def test_central_gate_on_replaces_the_legacy_denylist(tmp_path: Path) -> None:
    auth = _auth(tmp_path, session_enforcement="on")
    assert type(auth.revocations) is NoRevocations
    assert auth.sessions.__class__.__name__ == "CentralSessionGate"


def test_the_legacy_denylist_exists_only_when_enforcement_is_off(tmp_path: Path) -> None:
    auth = _auth(tmp_path, session_enforcement="off")
    assert isinstance(auth.revocations, SqlSessionRevocations)


@pytest.mark.parametrize(
    "overrides",
    [
        {"db_routing": "on"},
        {"joined_commands": "required"},
    ],  # a deployed env: test_session_enforcement_required
)
def test_boot_refuses_enforcement_off_where_the_denylist_would_be_live(
    tmp_path: Path, overrides: dict[str, object]
) -> None:
    with pytest.raises(RuntimeError, match="session_enforcement=off is refused"):
        _auth(tmp_path, session_enforcement="off", **overrides)
