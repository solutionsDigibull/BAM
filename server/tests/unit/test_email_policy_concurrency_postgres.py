# ruff: noqa: S106, S608, E501, RUF100, F811, F401
"""Tenant email-domain policy under REAL concurrent clients (tracked follow-up 1, RED).

`bam_auth.email_policy_update_v1` takes a per-tenant EXCLUSIVE advisory lock (plus FOR UPDATE on the
policy row); every eligibility check takes the SHARED lock (plus FOR SHARE). The advisory lock exists
for the case the row lock cannot cover: NO policy row yet. Until now this was reviewed and exercised
sequentially only. Here every client is its own thread on its own database connection, released
together by a barrier, against the owned scratch cluster (skip-gated like its siblings).

What is proven
- epc01/02: the lock really blocks across connections, in both directions, by `pg_locks`.
- epc03 (a): across rounds that each start with NO policy row, activations racing policy updaters never
  commit against a stale policy. Each activation, still inside its transaction (it holds the shared
  lock), reads the committed policy twice, 20 ms apart: the two reads must be identical (no policy
  change can commit while it holds the lock) and the activation may be ACTIVE only if its mailbox was
  eligible under that policy.
- epc04 (b): N updaters all try the FIRST save (expected version 0) at once: exactly one wins (version
  1); every other gets the single opaque refusal (SQLSTATE SBAUT, never a unique violation); one
  policy row, one audit row. A chain of updates that follows returns versions 2..S with no gap or
  duplicate (no lost update) and one audit row per success.
- epc05/06: the test has teeth. In a throw-away scratch database ONLY, the exclusive lock (epc05) or
  the shared lock (epc06) is removed from the routine with CREATE OR REPLACE and the same scenario is
  shown to FAIL. The reviewed lock is never touched outside that scratch database.
"""

import random
import re
import threading
import time
import uuid
from typing import Any

import psycopg
import pytest
from sbam_api.db.platform_email_policy_sql import (
    AUTH_ELIGIBLE_SQL,
    UPDATE_SQL,
    replace_sql,
)
from sbam_api.tenancy.provisioning import install_email_policy_authority
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool
from test_central_authority_postgres import A, World, w
from test_provisioning_mirror_postgres import CALL, Op, jw

pytest_plugins = ("test_project_tenant_root_postgres",)

UPDATE = "SELECT o_version FROM bam_auth.email_policy_update_v1(%s,%s,%s,%s,%s,%s)"
ROUNDS = 5  # each round starts with no policy row: the case only the advisory lock covers
UPDATERS = 6
ACTIVATORS = 4
ACTIVATIONS_PER_ROUND = 8
HOLD = 0.02  # seconds an activation keeps its transaction (and shared lock) open
JITTER = 0.04  # updaters start up to this much later, so the interleavings differ per round
CHAIN_STEPS = 6  # policy changes each updater makes after the first-save race
POLICIES: list[tuple[str, list[str], list[str]]] = [
    ("allowlist", ["example.test"], ["company"]),
    ("allowlist", ["elsewhere.example"], ["company"]),
    ("any", [], []),
    ("allowlist", ["example.test", "also.example"], ["company", "public"]),
]


@pytest.fixture
def ew(jw: World):  # type: ignore[no-untyped-def]
    """The central-authority world with the job login, plus the email-policy routines installed."""
    engine = create_engine(
        jw.db.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
    )
    try:
        with engine.begin() as conn:
            install_email_policy_authority(conn)
    finally:
        engine.dispose()
    return jw


# --- helpers -------------------------------------------------------------------------------------


def snapshot(world: World) -> tuple[str, int, list[str]]:
    """The COMMITTED policy of tenant A: (mode, version, domains); no row is ('any', 0, [])."""
    with world.root() as c:
        row = c.execute(
            "SELECT mode,row_version FROM sbam.tenant_email_policy WHERE tenant_id=%s AND deleted_at IS NULL",
            (A,),
        ).fetchone()
        doms = sorted(
            r[0]
            for r in c.execute(
                "SELECT domain FROM sbam.tenant_email_domain WHERE tenant_id=%s AND deleted_at IS NULL",
                (A,),
            )
        )
    return (row[0], row[1], doms) if row else ("any", 0, [])


def eligible(email: str, snap: tuple[str, int, list[str]]) -> bool:
    return snap[0] == "any" or email.rsplit("@", 1)[1].lower() in snap[2]


def audit_count(world: World) -> int:
    with world.root() as c:
        return int(
            c.execute(
                "SELECT count(*) FROM sbam.audit_log WHERE tenant_id=%s AND action='EMAIL_POLICY_UPDATED'",
                (A,),
            ).fetchone()[0]
        )


def reset_policy(world: World) -> None:
    with world.root() as c:
        c.execute("DELETE FROM sbam.tenant_email_domain WHERE tenant_id=%s", (A,))
        c.execute("DELETE FROM sbam.tenant_email_policy WHERE tenant_id=%s", (A,))


def refused(exc: BaseException) -> bool:
    return isinstance(exc, psycopg.Error) and "authority refused" in str(exc)


def update(world: World, policy: tuple[str, list[str], list[str]], expected: int) -> int:
    mode, domains, kinds = policy
    with world.as_("a_cmd", autocommit=True) as c:
        c.execute("SET lock_timeout='30s'")
        row = c.execute(
            UPDATE, (mode, domains, kinds, expected, "actor-stress", f"corr-{uuid.uuid4().hex}")
        ).fetchone()
    assert row is not None
    return int(row[0])


def run_threads(targets: list[Any]) -> list[BaseException]:
    """Start every target on its own thread behind one barrier; return what escaped them."""
    barrier = threading.Barrier(len(targets))
    errors: list[BaseException] = []

    def wrap(fn: Any) -> Any:
        def go() -> None:
            try:
                barrier.wait(timeout=30)
                fn()
            except BaseException as exc:  # noqa: BLE001 - reported to the test
                errors.append(exc)

        return go

    threads = [threading.Thread(target=wrap(t), daemon=True) for t in targets]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=120)
    assert not any(t.is_alive() for t in threads), "a client hung: the lock deadlocked or starved"
    return errors


class FirstSave:
    """N updaters, all with expected version 0 against a tenant that has no policy row."""

    def __init__(self, world: World, n: int = UPDATERS) -> None:
        self.world, self.n = world, n
        self.wins: list[tuple[int, int]] = []  # (updater, version)
        self.refusals = 0
        self.other: list[BaseException] = []  # anything but the one opaque refusal
        self._lock = threading.Lock()
        self.audit0 = audit_count(world)

    def target(self, i: int) -> Any:
        def go() -> None:
            time.sleep(random.uniform(0, JITTER))  # noqa: S311 - test jitter
            policy = ("allowlist", [f"first{i}.example"], ["company"])
            try:
                version = update(self.world, policy, 0)
            except BaseException as exc:  # noqa: BLE001
                with self._lock:
                    if refused(exc):
                        self.refusals += 1
                    else:
                        self.other.append(exc)
                return
            with self._lock:
                self.wins.append((i, version))

        return go

    def targets(self) -> list[Any]:
        return [self.target(i) for i in range(self.n)]

    def violations(self) -> list[str]:
        out = []
        if len(self.wins) != 1:
            out.append(f"{len(self.wins)} first saves won (must be exactly 1)")
        if self.wins and self.wins[0][1] != 1:
            out.append(f"the winner returned version {self.wins[0][1]}, not 1")
        if self.other:
            out.append(
                f"non-refusal errors: {[type(e).__name__ + ': ' + str(e)[:80] for e in self.other]}"
            )
        with self.world.root() as c:
            rows = c.execute(
                "SELECT count(*) FROM sbam.tenant_email_policy WHERE tenant_id=%s", (A,)
            ).fetchone()[0]
        audit = audit_count(self.world) - self.audit0
        if rows != 1:
            out.append(f"{rows} policy rows (must be 1)")
        if audit != len(self.wins):
            out.append(f"{audit} audit rows for {len(self.wins)} successful saves")
        return out


class Activations:
    """Activations of pre-provisioned operations, each in an open transaction (it holds the shared lock)."""

    def __init__(self, world: World, ops: list[Op]) -> None:
        self.world, self.ops = world, ops
        self.results: list[tuple[Op, str, Any, Any]] = []
        self.other: list[BaseException] = []
        self._lock = threading.Lock()

    def target(self, mine: list[Op]) -> Any:
        def go() -> None:
            for op in mine:
                with self.world.as_("a_job", autocommit=False) as c:
                    c.execute("SET lock_timeout='30s'")
                    try:
                        status = c.execute(
                            CALL, (op.id, "ACTIVATE", str(op.subject), op.owner, op.fence)
                        ).fetchone()[0]
                    except psycopg.Error as exc:
                        c.rollback()
                        with self._lock:
                            if refused(exc):
                                self.results.append((op, "refused", None, None))
                            else:
                                self.other.append(exc)
                        continue
                    # still inside the transaction: the shared lock is held, so no policy change
                    # can commit between these two reads of the committed policy
                    first = snapshot(self.world)
                    time.sleep(HOLD)
                    second = snapshot(self.world)
                    c.commit()
                    with self._lock:
                        self.results.append((op, status, first, second))

        return go

    def targets(self, workers: int = ACTIVATORS) -> list[Any]:
        return [self.target(self.ops[i::workers]) for i in range(workers)]

    def violations(self) -> list[str]:
        out = [f"unexpected error: {type(e).__name__}: {str(e)[:100]}" for e in self.other]
        active_reported = set()
        for op, status, first, second in self.results:
            if status == "refused":
                continue
            active_reported.add(op.subject)
            if first != second:
                out.append(
                    f"{op.email}: the policy changed {first} -> {second} while the activation held the lock"
                )
            if not eligible(op.email, first):
                out.append(f"{op.email}: activated against a policy that excludes it: {first}")
        mine = {
            op.subject for op in self.ops
        }  # Op.users() lists the whole tenant: keep this round's
        db_active = {u[0] for u in self.ops[0].users() if u[1] == "ACTIVE" and u[0] in mine}
        if db_active != active_reported:
            out.append(
                f"ACTIVE in the database {len(db_active)} != reported {len(active_reported)}"
            )
        if len(self.results) != len(self.ops):
            out.append(f"{len(self.results)} outcomes for {len(self.ops)} activations")
        return out


def provision(world: World, n: int) -> list[Op]:
    ops = [Op(world) for _ in range(n)]
    for op in ops:
        assert op.call("CREATE_INVITED") == "INVITED"
        op.prepared()
    return ops


def chain(world: World, steps: int, versions: list[int], lock: threading.Lock, who: int) -> Any:
    """Make `steps` policy changes, each from a fresh read, retrying on a stale version."""

    def go() -> None:
        done = 0
        while done < steps:
            current = snapshot(world)[1]
            try:
                version = update(world, POLICIES[(who + done) % len(POLICIES)], current)
            except BaseException as exc:  # noqa: BLE001
                if refused(exc):  # lost the race for this version: read again
                    continue
                raise
            with lock:
                versions.append(version)
            done += 1

    return go


# --- the lock blocks across real connections -----------------------------------------------------


def waiting_on_the_policy_lock(world: World, mode: str, timeout: float = 10.0) -> bool:
    """True once some backend of THIS database waits (not granted) for an advisory lock in `mode`. Only the
    policy routines take advisory locks here, and the scratch database is this test's own."""
    deadline = time.monotonic() + timeout
    with world.root() as root:
        while time.monotonic() < deadline:
            n = root.execute(
                "SELECT count(*) FROM pg_locks l WHERE l.locktype='advisory' AND NOT l.granted AND l.mode=%s "
                "AND l.database=(SELECT oid FROM pg_database WHERE datname=current_database())",
                (mode,),
            ).fetchone()[0]
            if n:
                return True
            time.sleep(0.05)
    return False


def test_epc01_an_update_waits_for_an_activation_that_holds_the_shared_lock(ew: World) -> None:
    op = provision(ew, 1)[0]
    held = ew.as_("a_job", autocommit=False)
    held.execute("SET lock_timeout='30s'")
    assert (
        held.execute(CALL, (op.id, "ACTIVATE", str(op.subject), op.owner, op.fence)).fetchone()[0]
        == "ACTIVE"
    )
    done: list[Any] = []
    t = threading.Thread(
        target=lambda: done.append(
            update(ew, ("allowlist", ["elsewhere.example"], ["company"]), 0)
        ),
        daemon=True,
    )
    t.start()
    try:
        assert waiting_on_the_policy_lock(
            ew, "ExclusiveLock"
        ), "the update did not wait for the shared lock"
        time.sleep(0.2)
        assert done == [] and snapshot(ew) == (
            "any",
            0,
            [],
        )  # not applied while the activation is open
    finally:
        held.commit()
        held.close()
    t.join(timeout=30)
    assert done == [1] and snapshot(ew)[:2] == ("allowlist", 1)
    assert [u[1] for u in op.users()] == ["ACTIVE"]  # the activation committed first, against 'any'


def test_epc02_an_activation_waits_for_an_update_that_holds_the_exclusive_lock(ew: World) -> None:
    op = provision(ew, 1)[0]
    blocker = ew.as_("a_cmd", autocommit=False)
    blocker.execute("SET lock_timeout='30s'")
    blocker.execute(
        UPDATE, ("allowlist", ["elsewhere.example"], ["company"], 0, "actor-stress", "corr-hold")
    ).fetchone()
    out: list[Any] = []

    def activate() -> None:
        try:
            with ew.as_("a_job", autocommit=True) as c:
                c.execute("SET lock_timeout='30s'")
                out.append(
                    c.execute(
                        CALL, (op.id, "ACTIVATE", str(op.subject), op.owner, op.fence)
                    ).fetchone()[0]
                )
        except BaseException as exc:  # noqa: BLE001
            out.append(exc)

    t = threading.Thread(target=activate, daemon=True)
    t.start()
    try:
        assert waiting_on_the_policy_lock(
            ew, "ShareLock"
        ), "the activation did not wait for the exclusive lock"
        assert out == []
    finally:
        blocker.commit()
        blocker.close()
    t.join(timeout=30)
    assert len(out) == 1 and refused(out[0])  # it saw the NEW policy, which excludes example.test
    assert [u[1] for u in op.users()] == ["INVITED"]


# --- (b) exactly one first save wins; (a) no activation commits against a stale policy -----------


def test_epc04_exactly_one_first_save_wins_and_the_chain_loses_no_update(ew: World) -> None:
    for round_no in range(ROUNDS):
        reset_policy(ew)
        first = FirstSave(ew)
        errors = run_threads(first.targets())
        assert errors == [], errors
        assert first.violations() == [], f"round {round_no}: {first.violations()}"
        assert first.refusals == UPDATERS - 1
        # a chain of changes from every updater at once: no gap, no duplicate, one audit row each
        versions: list[int] = [first.wins[0][1]]
        lock = threading.Lock()
        errors = run_threads([chain(ew, CHAIN_STEPS, versions, lock, i) for i in range(UPDATERS)])
        assert errors == [], errors
        assert sorted(versions) == list(range(1, 1 + 1 + UPDATERS * CHAIN_STEPS)), sorted(versions)
        assert snapshot(ew)[1] == 1 + UPDATERS * CHAIN_STEPS
        with ew.root() as c:
            rows = c.execute(
                "SELECT count(*) FROM sbam.tenant_email_policy WHERE tenant_id=%s", (A,)
            ).fetchone()[0]
        assert audit_count(ew) - first.audit0 == 1 + UPDATERS * CHAIN_STEPS and rows == 1


def test_epc03_no_activation_commits_against_a_stale_policy(ew: World) -> None:
    outcomes = {"active": 0, "refused": 0}
    for round_no in range(ROUNDS):
        reset_policy(
            ew
        )  # no row: the advisory lock is the only thing between a first save and an activation
        acts = Activations(ew, provision(ew, ACTIVATIONS_PER_ROUND))
        first = FirstSave(ew, n=2)  # first saves race the activations; then more changes
        versions: list[int] = []
        lock = threading.Lock()
        errors = run_threads(
            acts.targets()
            + first.targets()
            + [chain(ew, CHAIN_STEPS, versions, lock, i) for i in range(2)]
        )
        # the chain threads may start before any row exists: version 0 then refuses (stale), retried
        assert errors == [], errors
        assert acts.violations() == [], f"round {round_no}: {acts.violations()}"
        for _op, status, *_ in acts.results:
            outcomes["refused" if status == "refused" else "active"] += 1
    assert sum(outcomes.values()) == ROUNDS * ACTIVATIONS_PER_ROUND
    print(f"epc03 outcomes over {ROUNDS} rounds: {outcomes}")


# --- the test has teeth: remove a lock in a scratch database and the same scenario fails ----------


def _without(sql_text: str, pattern: str) -> str:
    out, n = re.subn(pattern, "", sql_text)
    assert n == 1, "the lock line to remove was not found exactly once"
    return out


def test_epc05_without_the_exclusive_lock_the_first_save_race_is_caught(ew: World) -> None:
    """Scratch database only: update_v1 loses its advisory lock (the row lock still exists, but there is no
    row on a first save). The first-save race must then produce a violation."""
    weakened = _without(UPDATE_SQL, r"\n PERFORM pg_advisory_xact_lock\(hashtextextended[^\n]*;")
    with ew.root() as c:
        c.execute(replace_sql(weakened))
    caught = False
    for _ in range(40):
        reset_policy(ew)
        first = FirstSave(ew, n=8)
        run_threads(first.targets())
        if first.violations():
            caught = True
            break
    assert (
        caught
    ), "40 first-save races on an update routine WITHOUT its lock found nothing: the test has no teeth"


def test_epc06_without_the_shared_lock_a_stale_activation_is_caught(ew: World) -> None:
    """Scratch database only: the eligibility check loses its shared advisory lock. An activation that read
    'no policy' can then commit after a first allowlist save committed: the in-transaction reads differ
    or the mailbox is excluded."""
    weakened = _without(AUTH_ELIGIBLE_SQL, r"\n PERFORM pg_advisory_xact_lock_shared\([^\n]*;")
    with ew.root() as c:
        c.execute(replace_sql(weakened.replace("@SCHEMA@", "bam_auth")))
    caught = False
    for _ in range(40):
        reset_policy(ew)
        acts = Activations(ew, provision(ew, ACTIVATIONS_PER_ROUND))
        first = FirstSave(ew, n=2)
        run_threads(acts.targets() + first.targets())
        if acts.violations():
            caught = True
            break
    assert (
        caught
    ), "40 rounds on an eligibility check WITHOUT its shared lock found nothing: the test has no teeth"
