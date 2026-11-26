"""#1200 (BUG-15, FT-82): only an FDE approves a SOW. The state machines refuse the approval events
from SYSTEM or ADMIN, so neither the pipeline nor an admin path can move a SOW or a project to
approved on its own, and every transition into an approved state is an FDE event."""

import pytest
from sbam_contracts.state_machines import (
    Actor,
    InvalidTransition,
    InvalidTransitionCode,
    MachineName,
    ProjectPipelineState,
    SowVersionState,
    can_transition,
    machine,
)


@pytest.mark.parametrize("actor", [Actor.SYSTEM, Actor.ADMIN])
def test_1200_t03_approve_sow_is_refused_from_system_and_admin(actor: Actor) -> None:
    with pytest.raises(InvalidTransition) as err:
        can_transition(MachineName.PROJECT_PIPELINE, "SOW_REVIEW", "approve_sow", actor)
    assert err.value.code is InvalidTransitionCode.FORBIDDEN_ACTOR
    for state in ("GENERATED", "IN_REVIEW"):
        with pytest.raises(InvalidTransition) as err:
            can_transition(MachineName.SOW_VERSION, state, "approve", actor)
        assert err.value.code is InvalidTransitionCode.FORBIDDEN_ACTOR


def test_1200_t03b_every_way_into_an_approved_state_is_an_fde_event() -> None:
    into_project = [
        t
        for t in machine(MachineName.PROJECT_PIPELINE).transitions
        if t.to_state == ProjectPipelineState.SOW_APPROVED.value
    ]
    into_version = [
        t
        for t in machine(MachineName.SOW_VERSION).transitions
        if t.to_state == SowVersionState.APPROVED.value
    ]
    assert into_project and into_version
    assert {(t.event, t.actor) for t in into_project} == {("approve_sow", Actor.FDE)}
    assert {(t.event, t.actor) for t in into_version} == {("approve", Actor.FDE)}
    assert can_transition(MachineName.PROJECT_PIPELINE, "SOW_REVIEW", "approve_sow", Actor.FDE) == (
        "SOW_APPROVED"
    )
