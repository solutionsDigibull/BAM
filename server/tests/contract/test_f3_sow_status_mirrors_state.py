"""F-3 (docs/audit/10-state-machine-inventory.md): the API's SowVersionStatus mirrors the state
machine's SowVersionState. A state added to one and not the other would reach clients the DTO
can't name."""

from sbam_contracts.sow_api import SowVersionStatus
from sbam_contracts.state_machines import SowVersionState


def test_f3_t01_sow_version_status_mirrors_the_state_machine() -> None:
    assert {s.value for s in SowVersionStatus} == {s.value for s in SowVersionState}
