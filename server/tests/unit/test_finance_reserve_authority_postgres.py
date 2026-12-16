"""`bam_finance.reserve_v1` / `transition_v1` on real PostgreSQL (owned scratch fixture).

RED candidate (not reviewed, not installed anywhere else, zero EXECUTE grantees — see
`docs/security/finance-0116-reserve-foundation-red-packet.md`). Covers the mandatory acceptance
categories from `docs/security/writer-migration-patterns.md` §9 and
`docs/security/finance-caller-integration-plan.md` §D: positive, over-cap refusal, cross-account/
wrong-dispatch refusal, concurrent reserves never exceed the cap, replay returns one charge, and a
reused economic key (dispatch) with a different operation is refused.

Calls the routine as the superuser test connection (bypasses the ACL — there are zero grantees by
design); a separate structural test proves zero EXECUTE grantees exist for any other role.
"""

import json
import threading
import uuid
from decimal import Decimal
from typing import Any, cast

import psycopg
import pytest
from sbam_api.financial_reservations.reserve_security_sql import OWNER
from sbam_api.tenancy.provisioning import install_finance_authority
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool
from test_project_tenant_root_postgres import migrate

pytest_plugins = ("test_project_tenant_root_postgres",)

RESERVE = "SELECT * FROM bam_finance.reserve_v1(%s,%s,%s,%s,%s,%s,%s)"
TRANSITION = "SELECT * FROM bam_finance.transition_v1(%s,%s,%s,%s,%s,%s,%s,%s)"
CCY = "USD"


class World:
    def __init__(self, db: str, account: uuid.UUID) -> None:
        self.db, self.account = db, account

    def root(self) -> psycopg.Connection[Any]:
        return psycopg.connect(self.db, autocommit=True)

    def budget_row(self) -> tuple[Decimal, Decimal, int]:
        with self.root() as c:
            row = c.execute(
                "SELECT cap,held,revision FROM sbam.financial_budgets "
                "WHERE financial_account_id=%s AND currency=%s",
                (self.account, CCY),
            ).fetchone()
            assert row is not None
            return cast(tuple[Decimal, Decimal, int], row)

    def reserve(
        self,
        reservation_id: uuid.UUID,
        dispatch_id: uuid.UUID,
        amount: str,
        op: uuid.UUID,
        rev: int,
    ) -> tuple[str, uuid.UUID, int, int]:
        with self.root() as c:
            row = c.execute(
                RESERVE, (self.account, CCY, reservation_id, dispatch_id, amount, op, rev)
            ).fetchone()
            assert row is not None
            return cast(tuple[str, uuid.UUID, int, int], row)

    def transition(
        self,
        reservation_id: uuid.UUID,
        op: uuid.UUID,
        res_rev: int,
        budget_rev: int,
        kind: str,
        claim_id: uuid.UUID | None,
    ) -> tuple[str, uuid.UUID, int, int]:
        with self.root() as c:
            row = c.execute(
                TRANSITION,
                (self.account, CCY, reservation_id, op, res_rev, budget_rev, kind, claim_id),
            ).fetchone()
            assert row is not None
            return cast(tuple[str, uuid.UUID, int, int], row)

    def dispatch(self) -> uuid.UUID:
        """Seed one usable dispatch/price binding against the world's account/currency, exactly
        satisfying `sbam.guard_price_catalog()` (0088) — real guard, not test scaffolding."""
        price_id, dispatch_id = uuid.uuid4(), uuid.uuid4()
        fp = "sha256:" + "c" * 64
        effective_from, effective_until = "2020-01-01T00:00:00+00:00", "2999-01-01T00:00:00+00:00"
        payload = {
            "schema": "bam.usage-estimate/half-even-12/v1",
            "id": str(price_id),
            "financial_account_id": str(self.account),
            "model": "m",
            "currency": CCY,
            "effective_from": effective_from,
            "effective_until": effective_until,
            "rules": [["tok", "unit", "1", 1, []]],
        }
        with self.root() as c:
            c.execute(
                "INSERT INTO sbam.usage_price_versions(id,financial_account_id,model,fingerprint,"
                "currency,effective_from,effective_until,payload) VALUES(%s,%s,'m',%s,%s,%s,%s,%s)",
                (
                    price_id,
                    self.account,
                    fp,
                    CCY,
                    effective_from,
                    effective_until,
                    json.dumps(payload),
                ),
            )
            c.execute(
                "INSERT INTO sbam.dispatch_price_bindings(attempt_id,tenant_id,price_version_id,"
                "financial_account_id,model,price_fingerprint,pricing_at,attribution) VALUES"
                "(%s,NULL,%s,%s,'m',%s,'2025-06-01T00:00:00+00:00',%s)",
                (
                    dispatch_id,
                    price_id,
                    self.account,
                    fp,
                    json.dumps([None, None, None, None, None]),
                ),
            )
        return dispatch_id


@pytest.fixture
def w(root_db: str):  # type: ignore[no-untyped-def]
    migrate(root_db, "upgrade", "head")
    engine = create_engine(
        root_db.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
    )
    account = uuid.uuid4()
    try:
        with engine.begin() as conn:
            install_finance_authority(conn)
            conn.exec_driver_sql(
                "INSERT INTO sbam.financial_accounts(id,provider,external_account_ref,"
                "verification_sha256) VALUES(%s,'p','ref-'||%s,%s)",
                (account, str(account), "sha256:" + "a" * 64),
            )
            conn.exec_driver_sql(
                "INSERT INTO sbam.financial_budgets(id,financial_account_id,currency,cap,"
                "net_expense,held,policy_sha256,revision) VALUES(gen_random_uuid(),%s,%s,"
                "'1000.00',0,0,%s,1)",
                (account, CCY, "sha256:" + "b" * 64),
            )
        yield World(root_db, account)
    finally:
        engine.dispose()
        with psycopg.connect(root_db, autocommit=True) as c:
            c.execute(f'DROP OWNED BY "{OWNER}" CASCADE')
            c.execute(f'DROP ROLE IF EXISTS "{OWNER}"')


def test_fin_pg01_zero_execute_grantees(w: World) -> None:
    with w.root() as c:
        count = c.execute(
            """SELECT count(*) FROM pg_proc p
            CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
            WHERE p.pronamespace='bam_finance'::regnamespace
              AND p.proname IN ('reserve_v1','transition_v1') AND a.grantee<>p.proowner"""
        ).fetchone()
        assert count == (0,)
        owner = c.execute(
            """SELECT count(*) FROM pg_proc p
            WHERE p.pronamespace='bam_finance'::regnamespace
              AND p.proname IN ('reserve_v1','transition_v1')
              AND p.proowner=%s::regrole AND p.prosecdef""",
            (OWNER,),
        ).fetchone()
        assert owner == (2,)


def test_fin_pg02_positive_admit_exactly_one_write_one_event(w: World) -> None:
    dispatch_id, reservation_id, op = w.dispatch(), uuid.uuid4(), uuid.uuid4()
    outcome, rid, rev, brev = w.reserve(reservation_id, dispatch_id, "100.00", op, 1)
    assert (outcome, rid, rev, brev) == ("applied", reservation_id, 1, 2)
    _cap, held, revision = w.budget_row()
    assert (held, revision) == (Decimal("100.00"), 2)
    with w.root() as c:
        n = c.execute(
            "SELECT count(*) FROM sbam.financial_reservations WHERE id=%s", (reservation_id,)
        ).fetchone()
        assert n == (1,)
        n = c.execute(
            "SELECT count(*) FROM sbam.financial_budget_events WHERE operation_id=%s", (op,)
        ).fetchone()
        assert n == (1,)


def test_fin_pg03_over_cap_refused_zero_writes(w: World) -> None:
    dispatch_id, reservation_id, op = w.dispatch(), uuid.uuid4(), uuid.uuid4()
    with pytest.raises(psycopg.errors.Error, match="finance authority unavailable"):
        w.reserve(reservation_id, dispatch_id, "1000.01", op, 1)
    _, held, revision = w.budget_row()
    assert (held, revision) == (Decimal("0"), 1)
    with w.root() as c:
        n = c.execute(
            "SELECT count(*) FROM sbam.financial_reservations WHERE id=%s", (reservation_id,)
        ).fetchone()
        assert n == (0,)


def test_fin_pg04_wrong_account_binding_refused(w: World) -> None:
    dispatch_id = w.dispatch()
    other_account = uuid.uuid4()
    with w.root() as c:
        c.execute(
            "INSERT INTO sbam.financial_accounts(id,provider,external_account_ref,"
            "verification_sha256) VALUES(%s,'p','ref2',%s)",
            (other_account, "sha256:" + "a" * 64),
        )
        c.execute(
            "INSERT INTO sbam.financial_budgets(id,financial_account_id,currency,cap,net_expense,"
            "held,policy_sha256,revision) VALUES(gen_random_uuid(),%s,%s,'1000.00',0,0,%s,1)",
            (other_account, CCY, "sha256:" + "b" * 64),
        )
    with pytest.raises(psycopg.errors.Error, match="finance authority unavailable"):
        with psycopg.connect(w.db, autocommit=True) as conn:
            conn.execute(
                RESERVE,
                (other_account, CCY, uuid.uuid4(), dispatch_id, "10.00", uuid.uuid4(), 1),
            )


def test_fin_pg05_stale_budget_revision_refused(w: World) -> None:
    dispatch_id, reservation_id, op = w.dispatch(), uuid.uuid4(), uuid.uuid4()
    with pytest.raises(psycopg.errors.Error, match="finance authority unavailable"):
        w.reserve(reservation_id, dispatch_id, "10.00", op, 2)  # true revision is 1


def test_fin_pg06_replay_same_key_one_charge(w: World) -> None:
    dispatch_id, reservation_id, op = w.dispatch(), uuid.uuid4(), uuid.uuid4()
    first = w.reserve(reservation_id, dispatch_id, "50.00", op, 1)
    second = w.reserve(reservation_id, dispatch_id, "50.00", op, 1)
    assert second[0] == "replay"
    assert second[1:] == first[1:]
    _, held, revision = w.budget_row()
    assert (held, revision) == (Decimal("50.00"), 2)  # only ONE charge landed


def test_fin_pg06b_replay_fingerprint_is_scale_invariant(w: World) -> None:
    """A replay sent with a differently-SCALED (not differently-valued) amount literal must still
    be recognised as the same operation, not refused as a false fingerprint conflict. Proves the
    fingerprint hashes `amount::numeric(28,12)`, not a caller-dependent `::text` representation —
    '50.00', '50.0' and '50' are the same NUMERIC value with three different naive text forms."""
    dispatch_id, reservation_id, op = w.dispatch(), uuid.uuid4(), uuid.uuid4()
    first = w.reserve(reservation_id, dispatch_id, "50.00", op, 1)
    for differently_scaled in ("50.0", "50", "50.000000000000"):
        again = w.reserve(reservation_id, dispatch_id, differently_scaled, op, 1)
        assert again[0] == "replay", f"{differently_scaled!r} must replay, not conflict"
        assert again[1:] == first[1:]
    _, held, revision = w.budget_row()
    assert (held, revision) == (Decimal("50.00"), 2)  # still only ONE charge landed


def test_fin_pg07_dispatch_reused_by_different_operation_refused(w: World) -> None:
    dispatch_id = w.dispatch()
    w.reserve(uuid.uuid4(), dispatch_id, "10.00", uuid.uuid4(), 1)
    with pytest.raises(psycopg.errors.Error, match="finance authority unavailable"):
        w.reserve(uuid.uuid4(), dispatch_id, "10.00", uuid.uuid4(), 2)


def test_fin_pg08_concurrent_reserves_never_exceed_cap(w: World) -> None:
    """Two concurrent reserves whose combined amount exceeds the cap: exactly one must land."""
    d1, d2 = w.dispatch(), w.dispatch()
    results: list[BaseException | None] = [None, None]

    def go(i: int, dispatch_id: uuid.UUID) -> None:
        try:
            w.reserve(uuid.uuid4(), dispatch_id, "600.00", uuid.uuid4(), 1)
        except BaseException as exc:
            results[i] = exc

    t1 = threading.Thread(target=go, args=(0, d1))
    t2 = threading.Thread(target=go, args=(1, d2))
    t1.start()
    t2.start()
    t1.join()
    t2.join()
    succeeded = sum(1 for r in results if r is None)
    assert succeeded == 1, (
        "budget row lock must serialize concurrent reserves; cap must never be exceeded"
    )
    _, held, _ = w.budget_row()
    assert held == Decimal("600.00")


def test_fin_pg09_claim_then_cancel_refused_then_uncertain_then_cancel_from_held(w: World) -> None:
    dispatch_id, reservation_id, op1 = w.dispatch(), uuid.uuid4(), uuid.uuid4()
    w.reserve(reservation_id, dispatch_id, "100.00", op1, 1)
    claim_id = uuid.uuid4()
    outcome, _rid, rrev, brev = w.transition(reservation_id, uuid.uuid4(), 1, 2, "CLAIM", claim_id)
    assert (outcome, rrev, brev) == ("applied", 2, 3)
    # CANCEL is refused once claimed (only an unclaimed HELD reservation can be cancelled).
    with pytest.raises(psycopg.errors.Error, match="finance authority unavailable"):
        w.transition(reservation_id, uuid.uuid4(), 2, 3, "CANCEL", None)
    outcome, _rid, rrev, brev = w.transition(
        reservation_id, uuid.uuid4(), 2, 3, "UNCERTAIN", claim_id
    )
    assert (outcome, rrev, brev) == ("applied", 3, 4)
    _, held, revision = w.budget_row()
    assert (held, revision) == (Decimal("100.00"), 4)  # UNCERTAIN never refunds


def test_fin_pg10_cancel_unclaimed_refunds_held(w: World) -> None:
    dispatch_id, reservation_id, op1 = w.dispatch(), uuid.uuid4(), uuid.uuid4()
    w.reserve(reservation_id, dispatch_id, "250.00", op1, 1)
    outcome, _, rrev, brev = w.transition(reservation_id, uuid.uuid4(), 1, 2, "CANCEL", None)
    assert (outcome, rrev, brev) == ("applied", 2, 3)
    _, held, revision = w.budget_row()
    assert (held, revision) == (Decimal("0.00"), 3)


def test_fin_pg11_admission_sha256_matches_terminal_validator_recomputation(w: World) -> None:
    """`financial_reservations.admission_sha256` must equal EXACTLY what migration 0096's
    `validate_resolution_v1` (terminal settlement, frozen DDL, already live) independently
    recomputes and cross-checks at settlement time. A mismatch here means `apply_terminal_v1`
    could never settle a `reserve_v1` reservation. Recomputes 0096's own formula independently in
    SQL (not Python, and not by importing anything from `reserve_security_sql.py`) and asserts
    byte-for-byte equality with the stored value — the two must agree without either side being
    able to quietly drift, since 0096 is frozen and can never be edited to match this routine."""
    dispatch_id, reservation_id, op1 = w.dispatch(), uuid.uuid4(), uuid.uuid4()
    w.reserve(reservation_id, dispatch_id, "321.50", op1, 1)
    with w.root() as c:
        row = c.execute(
            "SELECT 'sha256:'||encode(sha256(convert_to(replace(jsonb_build_array("
            "'bam.financial-reservation/v1',r.id::text,b.id::text,b.financial_account_id::text,"
            "r.dispatch_id::text,b.currency,(r.amount*1000000000000)::numeric(38,0)::text,"
            "d.price_fingerprint,b.policy_sha256,d.attribution)::text,' ',''),'UTF8')),'hex') "
            "AS expected, r.admission_sha256 AS actual "
            "FROM sbam.financial_reservations r "
            "JOIN sbam.financial_budgets b ON b.id=r.budget_id "
            "JOIN sbam.dispatch_price_bindings d ON d.attempt_id=r.dispatch_id "
            "WHERE r.id=%s",
            (reservation_id,),
        ).fetchone()
        assert row is not None
        expected, actual = row
        assert actual == expected
