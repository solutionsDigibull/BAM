"""Writer `schema_sql/router.py::set_schema_sql_source`'s legacy branch (direct `service.set_source`
+
bare `session.commit()`, no joined authority) is EXEMPT because it is dead code in any deployed
environment: `runtime_for` (core/joined_mode.py) never returns a falsy value in
`joined_mode=="required"`
- it either returns the real runtime or raises 503 - and
  `Settings._joined_commands_required_when_deployed`
(core/settings.py) forces `joined_commands=="required"` whenever `SBAM_ENV` is deployed, with no
override.
Same proof shape as `identity/revocation.py::SqlSessionRevocations.revoke` and
`llm/router.py::invalidate`'s own dead-legacy-branch exemptions; the settings-side half of the
guarantee
is already pinned by
`test_routing_required_when_deployed.py::test_deployed_refuses_joined_commands_off`
and is not re-proven here, only the `runtime_for` half that completes the argument."""

from types import SimpleNamespace

import pytest
from sbam_api.core.conventions import ApiError
from sbam_api.core.joined_mode import runtime_for


def test_runtime_for_required_mode_never_returns_falsy() -> None:
    state = SimpleNamespace(joined_commands=None, joined_mode="required")
    with pytest.raises(ApiError) as caught:
        runtime_for(state)
    assert caught.value.status == 503


def test_runtime_for_required_mode_with_a_mounted_runtime_returns_it() -> None:
    sentinel = object()
    state = SimpleNamespace(joined_commands=sentinel, joined_mode="required")
    assert runtime_for(state) is sentinel


def test_runtime_for_non_required_mode_can_return_none() -> None:
    # This is the only state under which set_schema_sql_source's legacy branch is reachable at all
    # - and the settings validator (test_routing_required_when_deployed.py) proves it cannot occur
    # in any deployed environment, so the branch this unlocks is dead there, not merely untested.
    state = SimpleNamespace(joined_commands=None, joined_mode="off")
    assert runtime_for(state) is None
