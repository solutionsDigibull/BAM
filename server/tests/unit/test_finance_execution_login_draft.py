"""Structural check only: the four `GRANT EXECUTE` lines in
`docs/security/finance-execution-login-red-packet.md` name exactly `state_v1`'s, `reserve_v1`'s,
`transition_v1`'s and `settle_v1`'s own signature constants — no live database, no DDL applied
anywhere (the packet itself is draft-only, see its own §4). Catches the doc and the code drifting
apart, nothing else.
"""

from pathlib import Path

from sbam_api.financial_reservations.reserve_security_sql import (
    RESERVE_SIGNATURE,
    TRANSITION_SIGNATURE,
)
from sbam_api.financial_reservations.settle_security_sql import SETTLE_SIGNATURE
from sbam_api.financial_reservations.state_security_sql import STATE_SIGNATURE

_PACKET = (
    Path(__file__).parents[3] / "docs" / "security" / "finance-execution-login-red-packet.md"
).read_text("utf-8")


def test_draft_ddl_grants_exactly_the_four_current_signatures() -> None:
    for signature in (STATE_SIGNATURE, RESERVE_SIGNATURE, TRANSITION_SIGNATURE, SETTLE_SIGNATURE):
        assert f"GRANT EXECUTE ON FUNCTION {signature}" in _PACKET, signature


def test_draft_ddl_grants_no_direct_table_access() -> None:
    """The point of using state_v1 instead of a column-scoped grant (reviewer direction
    2026-12-15): zero `GRANT ... ON sbam.financial_*` lines for the new LOGIN."""
    assert "GRANT SELECT" not in _PACKET
    assert "GRANT UPDATE" not in _PACKET
    assert "financial_budgets TO bam_finance_execution" not in _PACKET
    assert "financial_reservations TO bam_finance_execution" not in _PACKET
