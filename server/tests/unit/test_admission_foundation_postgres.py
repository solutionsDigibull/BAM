"""Canonical0095 on explicitly owned synthetic PostgreSQL, never shared/live data."""

import uuid
from datetime import UTC, datetime
from decimal import Decimal

import psycopg
import pytest
from psycopg.types.json import Jsonb
from sbam_api.llm_admission.policy_snapshot import CapPolicySnapshot, MonetaryProfile
from sbam_contracts.budget import BudgetCaps
from sbam_contracts.state_machines import ProjectPipelineState
from test_consumer_inbox_postgres import migrate

pytest_plugins = ("test_consumer_inbox_postgres",)
BEFORE, THIS = "0094_financial_reservations", "0095_llm_admission_foundation"
NAMES = (
    "account_admission_modes",
    "admission_policy_snapshots",
    "admission_invocations",
    "admission_attempts",
    "admission_attempt_events",
    "scoped_quota_reservations",
    "scoped_quota_events",
)


def test_admission_pg01_canonical_upgrade_private_acl_empty_roundtrip(inbox_db: str) -> None:
    migrate(inbox_db, "upgrade", THIS)
    migrate(inbox_db, "upgrade", "head")
    migrate(inbox_db, "check")
    migrate(inbox_db, "downgrade", THIS)
    with psycopg.connect(inbox_db) as conn:
        assert THIS in {r[0] for r in conn.execute("SELECT version_num FROM sbam.alembic_version")}
        assert (
            conn.execute(
                """SELECT count(*) FROM pg_class c CROSS JOIN LATERAL
          aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
          WHERE c.relnamespace='sbam'::regnamespace AND c.relname=ANY(%s)
          AND a.grantee<>c.relowner""",
                (list(NAMES),),
            ).fetchone()
            == (0,)
        )
    migrate(inbox_db, "downgrade", BEFORE)
    migrate(inbox_db, "upgrade", THIS)
    migrate(inbox_db, "upgrade", "head")
    migrate(inbox_db, "check")
    migrate(inbox_db, "downgrade", THIS)


def test_admission_pg02_parent_busy_refuses_without_partial_schema(inbox_db: str) -> None:
    from sqlalchemy.exc import OperationalError

    migrate(inbox_db, "upgrade", BEFORE)
    with psycopg.connect(inbox_db) as conn:
        conn.execute("LOCK TABLE sbam.temporal_runs IN ROW EXCLUSIVE MODE")
        with pytest.raises(OperationalError, match="lock"):
            migrate(inbox_db, "upgrade", THIS)
    with psycopg.connect(inbox_db) as conn:
        assert conn.execute(
            "SELECT to_regclass('sbam.account_admission_modes'),version_num "
            "FROM sbam.alembic_version"
        ).fetchone() == (None, BEFORE)


def test_admission_pg03_collision_is_not_adopted(inbox_db: str) -> None:
    migrate(inbox_db, "upgrade", BEFORE)
    with psycopg.connect(inbox_db) as conn:
        conn.execute("CREATE TABLE sbam.admission_attempts(id integer PRIMARY KEY)")
        conn.execute("INSERT INTO sbam.admission_attempts VALUES(17)")
    with pytest.raises(RuntimeError, match="collision"):
        migrate(inbox_db, "upgrade", THIS)
    with psycopg.connect(inbox_db) as conn:
        assert conn.execute("SELECT id FROM sbam.admission_attempts").fetchone() == (17,)


def test_admission_pg04_unknown_default_grants_refused(inbox_db: str) -> None:
    migrate(inbox_db, "upgrade", BEFORE)
    with psycopg.connect(inbox_db) as conn:
        conn.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA sbam GRANT SELECT ON TABLES TO PUBLIC")
    with pytest.raises(RuntimeError, match="default privileges"):
        migrate(inbox_db, "upgrade", THIS)
    with psycopg.connect(inbox_db) as conn:
        assert conn.execute(
            "SELECT to_regclass('sbam.account_admission_modes'),version_num "
            "FROM sbam.alembic_version"
        ).fetchone() == (None, BEFORE)


# The owner fixture tests integrity only, never caller authority or a real provider verifier.

T, P, ACCOUNT, POLICY, INVOCATION, ATTEMPT, QUOTA = (uuid.UUID(int=i) for i in range(951, 958))
H = "sha256:" + "a" * 64
NOW = datetime(2026, 12, 5, tzinfo=UTC)
SNAPSHOT = CapPolicySnapshot(
    T, P, None, 0, BudgetCaps(), MonetaryProfile("v1", Decimal(10), None, None)
)


def stage(conn: psycopg.Connection[tuple[object, ...]], *, events: bool = True) -> None:
    conn.execute(
        "INSERT INTO sbam.tenants(id,name,status,row_version)VALUES(%s,'fixture','ACTIVE',1)", (T,)
    )
    conn.execute(
        "INSERT INTO sbam.projects(id,tenant_id,name,state,status,row_version) "
        "VALUES(%s,%s,'fixture',%s,'ACTIVE',1)",
        (P, T, next(iter(ProjectPipelineState)).value),
    )
    conn.execute(
        "INSERT INTO sbam.financial_accounts(id,provider,external_account_ref,verification_sha256) "
        "VALUES(%s,'fixture','fixture',%s)",
        (ACCOUNT, H),
    )
    audit = uuid.uuid4()
    conn.execute(
        "INSERT INTO sbam.audit_log(id,actor_id,action,entity_type,entity_id,correlation_id) "
        "VALUES(%s,'SYSTEM','ADMISSION_MODE_CHANGED','account_admission_modes',%s,'fixture')",
        (audit, str(ACCOUNT)),
    )
    conn.execute(
        "INSERT INTO sbam.account_admission_modes(financial_account_id,mode,generation,"
        "rollout_sha256,audit_id,created_at,changed_at)VALUES(%s,'LEGACY',1,%s,%s,%s,%s)",
        (ACCOUNT, H, audit, NOW, NOW),
    )
    conn.execute(
        "INSERT INTO sbam.admission_policy_snapshots(id,tenant_id,project_id,row_version,"
        "cap_source_version,fingerprint,policy_document,captured_at)VALUES(%s,%s,%s,1,0,%s,%s,%s)",
        (POLICY, T, P, SNAPSHOT.fingerprint(), Jsonb(SNAPSHOT.document()), NOW),
    )
    conn.execute(
        "INSERT INTO sbam.admission_invocations(id,tenant_id,project_id,row_version,"
        "logical_command_key,call_slot,financial_account_id,backend,mode_generation,"
        "request_sha256,prompt_sha256,schema_sha256,routing_sha256,source_ref_sha256)"
        "VALUES(%s,%s,%s,1,%s,'fixture',%s,'LEGACY',1,%s,%s,%s,%s,%s)",
        (INVOCATION, T, P, H, ACCOUNT, H, H, H, H, H),
    )
    conn.execute(
        "INSERT INTO sbam.admission_attempts(id,tenant_id,project_id,row_version,invocation_id,"
        "ordinal,policy_snapshot_id,request_sha256,authority_ref_sha256,original_fence_sha256,"
        "state,transition_version,prepared_at,changed_at) "
        "VALUES(%s,%s,%s,1,%s,1,%s,%s,%s,%s,'PREPARED',1,%s,%s)",
        (ATTEMPT, T, P, INVOCATION, POLICY, H, H, H, NOW, NOW),
    )
    conn.execute(
        "INSERT INTO sbam.scoped_quota_reservations(id,tenant_id,project_id,row_version,"
        "attempt_id,policy_snapshot_id,scope_kind,scope_key,unit,reserved,held,consumed,state,"
        "transition_version)VALUES(%s,%s,%s,1,%s,%s,'TOKEN_WORKFLOW',%s,'TOKEN',10,10,0,'HELD',1)",
        (QUOTA, T, P, ATTEMPT, POLICY, H),
    )
    if events:
        conn.execute(
            "INSERT INTO sbam.admission_attempt_events(id,tenant_id,project_id,row_version,"
            "attempt_id,sequence,operation_id,attempt_version,next_state,fingerprint,"
            "evidence_sha256,quality,recorded_at)"
            "VALUES(%s,%s,%s,1,%s,1,%s,1,'PREPARED',%s,%s,'REPORTED',%s)",
            (uuid.uuid4(), T, P, ATTEMPT, uuid.uuid4(), H, H, NOW),
        )
        conn.execute(
            "INSERT INTO sbam.scoped_quota_events(id,tenant_id,project_id,row_version,"
            "reservation_id,sequence,operation_id,reservation_version,scope_kind,scope_key,"
            "unit,kind,next_state,held_delta,consumed_delta,held_after,consumed_after,"
            "fingerprint,quality,evidence_sha256,recorded_at)"
            "VALUES(%s,%s,%s,1,%s,1,%s,1,'TOKEN_WORKFLOW',%s,'TOKEN','RESERVE','HELD',"
            "10,0,10,0,%s,'REPORTED',%s,%s)",
            (uuid.uuid4(), T, P, QUOTA, uuid.uuid4(), H, H, H, NOW),
        )


def test_admission_pg05_complete_retained_history_and_nonempty_refusal(inbox_db: str) -> None:
    migrate(inbox_db, "upgrade", THIS)
    with psycopg.connect(inbox_db) as conn:
        stage(conn)
    with pytest.raises(RuntimeError, match="nonempty"):
        migrate(inbox_db, "downgrade", BEFORE)
    with psycopg.connect(inbox_db) as conn:
        assert conn.execute(
            "SELECT held,consumed FROM sbam.scoped_quota_reservations"
        ).fetchone() == (10, 0)


def test_admission_pg06_projection_without_event_cannot_commit(inbox_db: str) -> None:
    migrate(inbox_db, "upgrade", THIS)
    with (
        pytest.raises(psycopg.errors.RaiseException, match="event"),
        psycopg.connect(inbox_db) as conn,
    ):
        stage(conn, events=False)
    with psycopg.connect(inbox_db) as conn:
        assert conn.execute("SELECT count(*) FROM sbam.admission_attempts").fetchone() == (0,)


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE sbam.admission_policy_snapshots SET cap_source_version=9",
        "UPDATE sbam.admission_invocations SET backend='FINANCIAL'",
        "UPDATE sbam.admission_attempts SET state='UNCERTAIN',transition_version=2",
        "UPDATE sbam.scoped_quota_reservations SET state='RELEASED',held=0,transition_version=2",
        "UPDATE sbam.admission_attempt_events SET quality='UNKNOWN'",
        "DELETE FROM sbam.scoped_quota_events",
        "TRUNCATE sbam.admission_attempts CASCADE",
    ],
)
def test_admission_pg07_history_and_projection_mutation_refused(
    inbox_db: str, statement: str
) -> None:
    migrate(inbox_db, "upgrade", THIS)
    with psycopg.connect(inbox_db) as conn:
        stage(conn)
    with pytest.raises(psycopg.errors.RaiseException), psycopg.connect(inbox_db) as conn:
        conn.execute(statement)


def test_admission_pg08_same_tenant_wrong_project_parent_denied(inbox_db: str) -> None:
    migrate(inbox_db, "upgrade", THIS)
    with psycopg.connect(inbox_db) as conn:
        stage(conn)
        other = uuid.uuid4()
        conn.execute(
            "INSERT INTO sbam.projects(id,tenant_id,name,state,status,row_version) "
            "VALUES(%s,%s,'other',%s,'ACTIVE',1)",
            (other, T, next(iter(ProjectPipelineState)).value),
        )
    with pytest.raises(psycopg.errors.ForeignKeyViolation), psycopg.connect(inbox_db) as conn:
        conn.execute(
            "INSERT INTO sbam.admission_attempts(id,tenant_id,project_id,row_version,invocation_id,"
            "ordinal,policy_snapshot_id,request_sha256,authority_ref_sha256,original_fence_sha256,"
            "state,transition_version,prepared_at,changed_at) "
            "VALUES(%s,%s,%s,1,%s,2,%s,%s,%s,%s,'PREPARED',1,%s,%s)",
            (uuid.uuid4(), T, other, INVOCATION, POLICY, H, H, H, NOW, NOW),
        )


def attempt_event(
    conn: psycopg.Connection[tuple[object, ...]], version: int, prior: str, state: str
) -> None:
    conn.execute(
        "INSERT INTO sbam.admission_attempt_events(id,tenant_id,project_id,row_version,"
        "attempt_id,sequence,operation_id,attempt_version,prior_state,next_state,fingerprint,"
        "evidence_sha256,quality,recorded_at)VALUES(%s,%s,%s,1,%s,%s,%s,%s,%s,%s,%s,%s,'REPORTED',%s)",
        (uuid.uuid4(), T, P, ATTEMPT, version, uuid.uuid4(), version, prior, state, H, H, NOW),
    )


def quota_event(
    conn: psycopg.Connection[tuple[object, ...]], version: int, prior: str, state: str, quality: str
) -> None:
    conn.execute(
        "INSERT INTO sbam.scoped_quota_events(id,tenant_id,project_id,row_version,"
        "reservation_id,sequence,operation_id,reservation_version,scope_kind,scope_key,"
        "unit,kind,prior_state,next_state,held_delta,consumed_delta,held_after,consumed_after,"
        "fingerprint,quality,evidence_sha256,recorded_at)"
        "VALUES(%s,%s,%s,1,%s,%s,%s,%s,'TOKEN_WORKFLOW',%s,'TOKEN',%s,%s,%s,0,0,10,0,%s,%s,%s,%s)",
        (
            uuid.uuid4(),
            T,
            P,
            QUOTA,
            version,
            uuid.uuid4(),
            version,
            H,
            state,
            prior,
            state,
            H,
            quality,
            H,
            NOW,
        ),
    )


def test_admission_pg09_claim_and_unknown_retain_original_exposure(inbox_db: str) -> None:
    migrate(inbox_db, "upgrade", THIS)
    claim = uuid.uuid4()
    with psycopg.connect(inbox_db) as conn:
        stage(conn)
        conn.execute(
            "UPDATE sbam.admission_attempts SET state='ADMITTED',transition_version=2,"
            "admitted_at=%s",
            (NOW,),
        )
        attempt_event(conn, 2, "PREPARED", "ADMITTED")
        conn.execute(
            "UPDATE sbam.admission_attempts SET state='CLAIMED',transition_version=3,"
            "claim_id=%s,claimed_at=%s",
            (claim, NOW),
        )
        attempt_event(conn, 3, "ADMITTED", "CLAIMED")
        conn.execute(
            "UPDATE sbam.scoped_quota_reservations SET state='CLAIMED',"
            "transition_version=2,claim_id=%s",
            (claim,),
        )
        quota_event(conn, 2, "HELD", "CLAIMED", "REPORTED")
    with psycopg.connect(inbox_db) as conn:
        conn.execute("UPDATE sbam.admission_attempts SET state='UNCERTAIN',transition_version=4")
        attempt_event(conn, 4, "CLAIMED", "UNCERTAIN")
        conn.execute(
            "UPDATE sbam.scoped_quota_reservations SET state='UNCERTAIN',transition_version=3"
        )
        quota_event(conn, 3, "CLAIMED", "UNCERTAIN", "UNKNOWN")
    with psycopg.connect(inbox_db) as conn:
        assert conn.execute("SELECT claim_id FROM sbam.admission_attempts").fetchone() == (claim,)
        assert conn.execute(
            "SELECT held,consumed FROM sbam.scoped_quota_reservations"
        ).fetchone() == (10, 0)
    with pytest.raises(psycopg.errors.RaiseException), psycopg.connect(inbox_db) as conn:
        conn.execute(
            "UPDATE sbam.admission_attempts SET state='OBSERVED',transition_version=5,"
            "claim_id=%s,observed_at=%s",
            (uuid.uuid4(), NOW),
        )


def test_admission_pg10_generation_can_advance_but_old_invocation_cannot_retry(
    inbox_db: str,
) -> None:
    migrate(inbox_db, "upgrade", THIS)
    with psycopg.connect(inbox_db) as conn:
        stage(conn)
        audit = uuid.uuid4()
        conn.execute(
            "INSERT INTO sbam.audit_log(id,actor_id,action,entity_type,entity_id,correlation_id) "
            "VALUES(%s,'SYSTEM','ADMISSION_MODE_CHANGED','account_admission_modes',%s,'fixture')",
            (audit, str(ACCOUNT)),
        )
        conn.execute("UPDATE sbam.account_admission_modes SET generation=2,audit_id=%s", (audit,))
    with (
        pytest.raises(psycopg.errors.RaiseException, match="stale"),
        psycopg.connect(inbox_db) as conn,
    ):
        conn.execute(
            "UPDATE sbam.admission_attempts SET state='ADMITTED',transition_version=2,"
            "admitted_at=%s",
            (NOW,),
        )
    with psycopg.connect(inbox_db) as conn:
        assert conn.execute(
            "SELECT mode_generation FROM sbam.admission_invocations"
        ).fetchone() == (1,)
        assert conn.execute("SELECT generation FROM sbam.account_admission_modes").fetchone() == (
            2,
        )


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE sbam.admission_attempts SET changed_at='infinity',"
        "transition_version=2,state='REFUSED'",
        "UPDATE sbam.admission_attempts SET state='ADMITTED',transition_version=2",
        "UPDATE sbam.scoped_quota_reservations SET held='NaN',"
        "transition_version=2,state='RELEASED'",
    ],
)
def test_admission_pg11_nonfinite_quantity_or_missing_clock_refused(
    inbox_db: str, statement: str
) -> None:
    migrate(inbox_db, "upgrade", THIS)
    with psycopg.connect(inbox_db) as conn:
        stage(conn)
    with pytest.raises(psycopg.errors.RaiseException), psycopg.connect(inbox_db) as conn:
        conn.execute(statement)


def test_admission_pg12_downgrade_refuses_later_parent_key_dependents(inbox_db: str) -> None:
    from sqlalchemy.exc import InternalError

    migrate(inbox_db, "upgrade", THIS)
    with psycopg.connect(inbox_db) as conn:
        conn.execute(
            "CREATE TABLE sbam.future_execution_probe(tenant_id uuid,project_id uuid,id uuid,"
            "FOREIGN KEY(tenant_id,project_id,id) REFERENCES "
            "sbam.temporal_runs(tenant_id,project_id,id))"
        )
    with pytest.raises(InternalError):
        migrate(inbox_db, "downgrade", BEFORE)
    with psycopg.connect(inbox_db) as conn:
        assert THIS in {r[0] for r in conn.execute("SELECT version_num FROM sbam.alembic_version")}
        assert conn.execute(
            "SELECT to_regclass('sbam.admission_attempts') IS NOT NULL"
        ).fetchone() == (True,)
