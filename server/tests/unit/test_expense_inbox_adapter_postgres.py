"""Replay/correction/rollback composition on the independently owned canonical PG fixture."""

from collections.abc import Callable, Iterator

import pytest
from sqlalchemy import Engine, text
from test_expense_inbox_adapter import (
    test_expense_adapter_t01_retained_posting_is_applied_once as apply_once,
)
from test_expense_inbox_adapter import (
    test_expense_adapter_t02_corroboration_and_transport_do_not_repeat_effect as corroborate,
)
from test_expense_inbox_adapter import (
    test_expense_adapter_t03_later_correction_cannot_change_old_delivery_fingerprint as correct,
)
from test_expense_inbox_adapter import (
    test_expense_adapter_t06_caller_rollback_keeps_source_but_removes_projection as rollback,
)
from test_expense_inbox_adapter import (
    test_expense_adapter_t08_callback_cannot_commit_root as refuse_commit,
)
from test_expense_inbox_adapter import (
    test_expense_adapter_t09_credit_keeps_signed_cumulative_economic_semantics as credit,
)
from test_expense_ledger import prepare

pytest_plugins = ("test_consumer_inbox_postgres",)


@pytest.fixture
def projection_pg(ready: Engine) -> Iterator[Engine]:
    prepare(ready)
    with ready.begin() as connection:
        connection.execute(
            text("CREATE TABLE projection_probe(posting_id TEXT PRIMARY KEY, amount TEXT NOT NULL)")
        )
    yield ready


@pytest.mark.parametrize(
    "case",
    [apply_once, corroborate, correct, rollback, refuse_commit, credit],
    ids=["once", "corroborating-transport", "correction", "rollback", "commit-refusal", "credit"],
)
def test_expense_adapter_pg01_real_ledger_and_inbox_compose(
    projection_pg: Engine,
    case: Callable[[Engine], None],
) -> None:
    # Same cases, actual canonical parent FKs/immutable triggers/deferred receipts.
    # Provider economic verification and actor authority remain synthetic/disabled.
    case(projection_pg)
