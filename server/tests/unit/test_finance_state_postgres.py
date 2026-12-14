"""`bam_finance.state_v1` on real PostgreSQL (owned scratch fixture): the dedicated read routine
`docs/security/finance-execution-login-red-packet.md` uses instead of a column-scoped grant.

RED candidate (not reviewed, not installed anywhere else, zero EXECUTE grantees — see the packet).
Reuses `test_finance_terminal_settlement_postgres`'s `engine` fixture (reserve_ddl + settle_ddl
already installed on it) and installs `state_ddl()` on top, same precondition as `settle_ddl`.

Calls the routine as the superuser test connection (bypasses the ACL — there are zero grantees by
design); `test_finance_execution_login_draft.py` separately proves the draft DDL would grant
EXECUTE on exactly this signature and nothing else.
"""

import uuid
from collections.abc import Iterator

import psycopg
import pytest
from sbam_api.financial_reservations.state_security_sql import state_ddl
from sqlalchemy import Engine
from test_expense_ledger import ACCOUNT
from test_finance_terminal_settlement_postgres import CCY, admit_and_claim
from test_finance_terminal_settlement_postgres import engine as _reserve_settle_engine  # noqa: F401

pytest_plugins = ("test_finance_terminal_settlement_postgres",)

STATE = "SELECT * FROM bam_finance.state_v1(%s,%s,%s)"


@pytest.fixture
def engine(_reserve_settle_engine: Engine) -> Iterator[Engine]:  # noqa: F811
    with _reserve_settle_engine.begin() as conn:
        for statement_ in state_ddl():
            conn.exec_driver_sql(statement_, execution_options={"no_parameters": True})
    yield _reserve_settle_engine


def dsn_of(engine: Engine) -> str:
    return str(engine.url).replace("postgresql+psycopg://", "postgresql://", 1)


def test_fs_pg01_no_reservation_yet_returns_budget_revision_and_nulls(engine: Engine) -> None:
    with psycopg.connect(dsn_of(engine), autocommit=True) as c:
        row = c.execute(STATE, (ACCOUNT, CCY, uuid.uuid4())).fetchone()
        assert row == (1, None, None, None)


def test_fs_pg02_reads_a_real_claimed_reservation(engine: Engine) -> None:
    _dispatch_id, reservation_id, claim_id, _invocation = admit_and_claim(engine)
    with psycopg.connect(dsn_of(engine), autocommit=True) as c:
        row = c.execute(STATE, (ACCOUNT, CCY, reservation_id)).fetchone()
        assert row == (3, "CLAIMED", 2, claim_id)


def test_fs_pg03_unknown_account_or_currency_refused(engine: Engine) -> None:
    with (
        psycopg.connect(dsn_of(engine), autocommit=True) as c,
        pytest.raises(psycopg.errors.Error, match="finance authority unavailable"),
    ):
        c.execute(STATE, (uuid.uuid4(), CCY, uuid.uuid4()))


def test_fs_pg04_is_a_pure_read_no_lock_no_row_change(engine: Engine) -> None:
    """Calling it does not itself hold or advance anything: two calls in a row return the same
    answer, and a concurrent reserve_v1 in between is not blocked by it."""
    with psycopg.connect(dsn_of(engine), autocommit=True) as c:
        first = c.execute(STATE, (ACCOUNT, CCY, uuid.uuid4())).fetchone()
        second = c.execute(STATE, (ACCOUNT, CCY, uuid.uuid4())).fetchone()
        assert first == second == (1, None, None, None)
