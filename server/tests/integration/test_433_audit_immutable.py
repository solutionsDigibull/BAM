"""#433 PR2: `audit_log` is append-only for the runtime role, by grants and by triggers.

Live Compose stack, like test_433_runtime_role.py (whose engines and env handling it reuses).
"""

import uuid

import pytest
from sqlalchemy import Engine, text

from .test_433_runtime_role import _denied, app, owner  # noqa: F401 - app, owner are fixtures

pytestmark = pytest.mark.integration


def _audit_row(c: object, audit_id: uuid.UUID) -> None:
    c.execute(  # type: ignore[attr-defined]
        text(
            "INSERT INTO sbam.audit_log (id, actor_id, action, entity_type, correlation_id) "
            "VALUES (:a, 'SYSTEM', 't433', 't433', 'c')"
        ),
        {"a": audit_id},
    )


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE sbam.audit_log SET actor_id = actor_id",
        "DELETE FROM sbam.audit_log",
        "TRUNCATE sbam.audit_log",
        "ALTER TABLE sbam.audit_log DISABLE TRIGGER audit_log_append_only",
    ],
)
def test_433_audit_log_cannot_be_changed_by_the_runtime_role(
    app: Engine,  # noqa: F811
    sql: str,
) -> None:
    _denied(app, sql)


def test_433_audit_log_insert_and_select_still_work(app: Engine) -> None:  # noqa: F811
    audit_id = uuid.uuid4()
    with app.connect() as c:  # rolled back: no rows left
        _audit_row(c, audit_id)
        count = text("SELECT count(*) FROM sbam.audit_log WHERE id = :a")
        assert c.execute(count, {"a": audit_id}).scalar_one() == 1
        c.rollback()


def test_433_outbox_fk_and_dispatch_lock_work_without_update_on_audit_log(
    app: Engine,  # noqa: F811
) -> None:
    """The foreign key check runs as the table owner, so revoking UPDATE does not break the outbox.
    `pending_outbox` locks notification_outbox rows (FOR UPDATE SKIP LOCKED), not audit_log."""
    audit_id = uuid.uuid4()
    with app.connect() as c:
        _audit_row(c, audit_id)
        c.execute(
            text(
                "INSERT INTO sbam.notification_outbox (id, tenant_id, audit_id, type, payload) "
                "VALUES (:i, :t, :a, 't433', '{}')"
            ),
            {"i": uuid.uuid4(), "t": uuid.uuid4(), "a": audit_id},
        )
        locked = c.execute(
            text(
                "SELECT id FROM sbam.notification_outbox WHERE dispatched_at IS NULL "
                "ORDER BY id LIMIT 5 FOR UPDATE SKIP LOCKED"
            )
        ).all()
        assert locked
        c.rollback()


def test_433_every_frozen_table_and_the_audit_log_have_their_triggers_enabled(
    app: Engine,  # noqa: F811
) -> None:
    """A new `is_frozen` table must ship with its enabled `<table>_frozen` trigger (tgenabled 'O')."""
    with app.connect() as c:
        frozen = [
            r[0]
            for r in c.execute(
                text(
                    "SELECT table_name FROM information_schema.columns "
                    "WHERE table_schema = 'sbam' AND column_name = 'is_frozen'"
                )
            )
        ]
        enabled = {
            r[0]
            for r in c.execute(
                text(
                    "SELECT t.tgname FROM pg_trigger t JOIN pg_class k ON k.oid = t.tgrelid "
                    "JOIN pg_namespace n ON n.oid = k.relnamespace "
                    "WHERE n.nspname = 'sbam' AND NOT t.tgisinternal AND t.tgenabled = 'O'"
                )
            )
        }
    assert frozen, "no is_frozen tables found: the catalog query is wrong"
    missing = [t for t in frozen if f"{t}_frozen" not in enabled]
    assert not missing, f"is_frozen tables without an enabled <table>_frozen trigger: {missing}"
    assert {"audit_log_append_only", "audit_log_no_truncate"} <= enabled
