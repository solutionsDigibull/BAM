"""Disabled single-admission identity/quota foundations. Frozen DDL, no legacy triggers."""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0095_llm_admission_foundation"
down_revision: str | Sequence[str] | None = "0094_financial_reservations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FUNCTIONS = ("guard_admission_foundation", "guard_admission_event", "check_admission_projection")


def upgrade() -> None:
    bind = op.get_bind()
    if bind.scalar(
        text("""SELECT EXISTS (
      SELECT 1 FROM pg_catalog.pg_default_acl d
      CROSS JOIN LATERAL pg_catalog.aclexplode(d.defaclacl) a
      WHERE d.defaclrole=current_user::regrole::oid
        AND d.defaclnamespace IN (0,'sbam'::regnamespace::oid)
        AND d.defaclobjtype IN ('r','f') AND a.grantee<>d.defaclrole
        AND NOT (d.defaclobjtype='r' AND NOT a.is_grantable
          AND a.grantee=coalesce(to_regrole('sbam_app')::oid,0)))""")
    ):
        raise RuntimeError("unreviewed admission foundation default privileges")
    for name in RELATIONS:
        if bind.scalar(text("SELECT to_regclass(:name) IS NOT NULL"), {"name": "sbam." + name}):
            raise RuntimeError("admission target collision; no adoption")
    for name in FUNCTIONS:
        if bind.scalar(
            text("SELECT to_regprocedure(:name) IS NOT NULL"), {"name": "sbam." + name + "()"}
        ):
            raise RuntimeError("admission guard collision; no replacement")
    op.execute("""LOCK TABLE sbam.financial_accounts,sbam.audit_log,sbam.tenants,
      sbam.projects,sbam.users,sbam.temporal_runs,sbam.dispatch_price_bindings,
      sbam.financial_reservations,sbam.usage_observations,sbam.llm_calls
      IN SHARE ROW EXCLUSIVE MODE NOWAIT""")
    op.create_unique_constraint(
        "uq_temporal_runs_tenant_id_project_id_id",
        "temporal_runs",
        ["tenant_id", "project_id", "id"],
        schema="sbam",
    )
    for ddl in TABLES:
        op.execute(ddl)
    for name in RELATIONS:
        op.execute(f"REVOKE ALL ON sbam.{name} FROM PUBLIC")
        if bind.scalar(text("SELECT to_regrole('sbam_app') IS NOT NULL")):
            op.execute(f"REVOKE ALL ON sbam.{name} FROM sbam_app")
    if bind.scalar(
        text("""SELECT EXISTS (
      SELECT 1 FROM pg_catalog.pg_class c
      CROSS JOIN LATERAL pg_catalog.aclexplode(
        coalesce(c.relacl,pg_catalog.acldefault('r',c.relowner))) a
      WHERE c.relnamespace='sbam'::regnamespace AND c.relname=ANY(:names)
      AND a.grantee<>c.relowner)"""),
        {"names": list(RELATIONS)},
    ):
        raise RuntimeError("admission foundation tables must remain owner-only")
    op.execute("""CREATE FUNCTION sbam.guard_admission_foundation() RETURNS trigger
      LANGUAGE plpgsql SET search_path=pg_catalog AS $$
      DECLARE inv sbam.admission_invocations%ROWTYPE;
        att sbam.admission_attempts%ROWTYPE; mode_row sbam.account_admission_modes%ROWTYPE;
        fin sbam.financial_reservations%ROWTYPE;
        dispatch sbam.dispatch_price_bindings%ROWTYPE; item record;
      BEGIN
      IF TG_OP IN ('DELETE','TRUNCATE') THEN
        RAISE EXCEPTION 'admission identity and exposure retained'; END IF;
      FOR item IN SELECT key,value FROM jsonb_each_text(to_jsonb(NEW)) LOOP
        IF (item.key LIKE '%sha256' OR item.key='fingerprint') AND item.value IS NOT NULL
          AND item.value !~ '^sha256:[0-9a-f]{64}$' THEN
          RAISE EXCEPTION 'invalid admission evidence digest'; END IF;
        IF right(item.key,3)='_at' AND item.value IS NOT NULL
          AND NOT isfinite(item.value::timestamptz) THEN
          RAISE EXCEPTION 'finite admission lifecycle clock required'; END IF;
      END LOOP;
      IF TG_TABLE_NAME='account_admission_modes' THEN
        IF NOT EXISTS(SELECT 1 FROM sbam.audit_log a WHERE a.id=NEW.audit_id
          AND a.tenant_id IS NULL AND a.entity_type='account_admission_modes'
          AND a.entity_id=NEW.financial_account_id::text AND a.action='ADMISSION_MODE_CHANGED')
        THEN RAISE EXCEPTION 'mode requires retained exact operator audit'; END IF;
        IF TG_OP='UPDATE' AND (NEW.financial_account_id<>OLD.financial_account_id
          OR NEW.created_at<>OLD.created_at OR NEW.generation<>OLD.generation+1
          OR NEW.audit_id=OLD.audit_id OR NEW.changed_at<OLD.changed_at) THEN
          RAISE EXCEPTION 'mode generation must advance without rewriting identity'; END IF;
        RETURN NEW;
      END IF;
      IF NEW.id='00000000-0000-0000-0000-000000000000'::uuid OR NEW.deleted_at IS NOT NULL THEN
        RAISE EXCEPTION 'admission evidence cannot be a zero or deleted identity'; END IF;
      IF TG_TABLE_NAME IN ('admission_policy_snapshots','admission_invocations') THEN
        IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'admission snapshot identity immutable'; END IF;
      END IF;
      IF TG_TABLE_NAME='admission_policy_snapshots' THEN
        IF jsonb_typeof(NEW.policy_document) IS DISTINCT FROM 'object'
          OR NEW.policy_document->>'format' IS DISTINCT FROM 'bam.admission-policy-snapshot/v1'
          OR NEW.policy_document->>'tenant_id' IS DISTINCT FROM NEW.tenant_id::text
          OR NEW.policy_document->>'project_id' IS DISTINCT FROM NEW.project_id::text
          OR NEW.policy_document->'cap_source'->>'version' IS DISTINCT FROM
      NEW.cap_source_version::text
          OR NEW.policy_document->'cap_source'->>'id' IS DISTINCT FROM NEW.cap_source_id::text
          OR NEW.policy_document->'cap_source'->>'token_definition' IS DISTINCT FROM
            'sha256:398b9ed08d2cdb1d7e8dc84d87b64ba126c68fcbf7fbf81a3fe7570297d0d7ff'
          OR jsonb_typeof(NEW.policy_document->'caps') IS DISTINCT FROM 'object'
          OR jsonb_typeof(NEW.policy_document->'monetary') IS DISTINCT FROM 'object'
          OR NOT isfinite(NEW.captured_at)
        THEN RAISE EXCEPTION 'exact cap values/source snapshot required'; END IF;
        RETURN NEW;
      END IF;
      IF TG_TABLE_NAME='admission_invocations' THEN
        SELECT * INTO mode_row FROM sbam.account_admission_modes
          WHERE financial_account_id=NEW.financial_account_id;
        IF NOT FOUND OR mode_row.mode<>NEW.backend OR mode_row.generation<>NEW.mode_generation
          OR length(NEW.call_slot)=0 THEN
          RAISE EXCEPTION 'invocation requires current explicit backend enrollment'; END IF;
        RETURN NEW;
      END IF;
      IF TG_TABLE_NAME='admission_attempts' THEN
        SELECT * INTO inv FROM sbam.admission_invocations WHERE id=NEW.invocation_id;
        IF NOT FOUND THEN RAISE EXCEPTION 'original invocation missing'; END IF;
        IF TG_OP='INSERT' OR NEW.state IN ('ADMITTED','CLAIMED') THEN
          SELECT * INTO mode_row FROM sbam.account_admission_modes
            WHERE financial_account_id=inv.financial_account_id;
          IF NOT FOUND OR mode_row.mode<>inv.backend OR mode_row.generation<>inv.mode_generation
          THEN RAISE EXCEPTION 'stale invocation backend cannot dispatch'; END IF;
        END IF;
        IF (inv.backend='LEGACY' AND (NEW.dispatch_id IS NOT NULL
              OR NEW.financial_reservation_id IS NOT NULL)) OR
           (inv.backend='FINANCIAL' AND NEW.dispatch_id IS DISTINCT FROM NEW.id)
        THEN RAISE EXCEPTION 'one immutable backend/dispatch identity required'; END IF;
        IF inv.backend='FINANCIAL' THEN
          SELECT * INTO dispatch FROM sbam.dispatch_price_bindings WHERE attempt_id=NEW.id;
          IF NOT FOUND OR dispatch.tenant_id IS DISTINCT FROM NEW.tenant_id
             OR dispatch.financial_account_id<>inv.financial_account_id THEN
            RAISE EXCEPTION 'prepared dispatch scope/account mismatch'; END IF;
        END IF;
        IF (NEW.admitted_at IS NOT NULL AND NEW.admitted_at<NEW.prepared_at)
          OR (NEW.claimed_at IS NOT NULL AND (NEW.admitted_at IS NULL
            OR NEW.claimed_at<NEW.admitted_at))
          OR (NEW.observed_at IS NOT NULL AND (NEW.claimed_at IS NULL
            OR NEW.observed_at<NEW.claimed_at))
          OR NEW.changed_at<NEW.prepared_at
          OR (NEW.state IN ('ADMITTED','CLAIMED','UNCERTAIN','OBSERVED')
            AND NEW.admitted_at IS NULL)
          OR (NEW.state IN ('CLAIMED','UNCERTAIN','OBSERVED') AND NEW.claimed_at IS NULL)
          OR (NEW.state='OBSERVED' AND NEW.observed_at IS NULL)
          OR (NEW.admitted_at IS NOT NULL AND NEW.admitted_at>NEW.changed_at)
          OR (NEW.claimed_at IS NOT NULL AND NEW.claimed_at>NEW.changed_at)
          OR (NEW.observed_at IS NOT NULL AND NEW.observed_at>NEW.changed_at)
        THEN RAISE EXCEPTION 'invalid attempt lifecycle anchors'; END IF;
        IF TG_OP='INSERT' THEN
          IF NEW.state<>'PREPARED' OR NEW.transition_version<>1 OR NEW.claim_id IS NOT NULL
            OR NEW.admitted_at IS NOT NULL OR NEW.claimed_at IS NOT NULL OR NEW.observed_at IS NOT
      NULL
            OR NEW.financial_reservation_id IS NOT NULL OR NEW.changed_at<>NEW.prepared_at
          THEN RAISE EXCEPTION 'invalid initial attempt'; END IF;
        ELSE
          IF NEW.transition_version<>OLD.transition_version+1 OR NEW.changed_at<OLD.changed_at
            OR
      (to_jsonb(NEW)-ARRAY['state','transition_version','claim_id','financial_reservation_id',
                'admitted_at','claimed_at','observed_at','changed_at','updated_at','row_version'])
              IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['state','transition_version','claim_id',
                'financial_reservation_id','admitted_at','claimed_at','observed_at','changed_at',
                'updated_at','row_version'])
            OR NOT ((OLD.state='PREPARED' AND NEW.state IN ('ADMITTED','REFUSED','CANCELLED'))
              OR (OLD.state='ADMITTED' AND NEW.state IN ('CLAIMED','CANCELLED'))
              OR (OLD.state='CLAIMED' AND NEW.state IN ('OBSERVED','UNCERTAIN'))
              OR (OLD.state='UNCERTAIN' AND NEW.state='OBSERVED'))
            OR (OLD.claim_id IS NOT NULL AND NEW.claim_id IS DISTINCT FROM OLD.claim_id)
            OR (OLD.admitted_at IS NOT NULL AND NEW.admitted_at IS DISTINCT FROM OLD.admitted_at)
            OR (OLD.claimed_at IS NOT NULL AND NEW.claimed_at IS DISTINCT FROM OLD.claimed_at)
            OR (OLD.observed_at IS NOT NULL AND NEW.observed_at IS DISTINCT FROM OLD.observed_at)
            OR (OLD.financial_reservation_id IS NOT NULL
              AND NEW.financial_reservation_id IS DISTINCT FROM OLD.financial_reservation_id)
          THEN RAISE EXCEPTION 'attempt identity/state/claim history retained'; END IF;
        END IF;
        IF inv.backend='FINANCIAL' AND NEW.state IN ('ADMITTED','CLAIMED') THEN
          SELECT * INTO fin FROM sbam.financial_reservations WHERE id=NEW.financial_reservation_id;
          IF NOT FOUND OR fin.dispatch_id<>NEW.id OR fin.tenant_id IS DISTINCT FROM NEW.tenant_id
             OR (NEW.state='ADMITTED' AND fin.state<>'HELD')
             OR (NEW.state='CLAIMED' AND (fin.state<>'CLAIMED' OR fin.claim_id<>NEW.claim_id))
          THEN RAISE EXCEPTION 'exact retained financial admission/claim required'; END IF;
        END IF;
        RETURN NEW;
      END IF;
      IF TG_TABLE_NAME='scoped_quota_reservations' THEN
        SELECT * INTO att FROM sbam.admission_attempts WHERE id=NEW.attempt_id;
        IF NEW.reserved::text IN ('NaN','Infinity','-Infinity')
          OR NEW.held::text IN ('NaN','Infinity','-Infinity')
          OR NEW.consumed::text IN ('NaN','Infinity','-Infinity') THEN
          RAISE EXCEPTION 'finite quota quantities required'; END IF;
        IF NOT FOUND OR att.policy_snapshot_id<>NEW.policy_snapshot_id OR
           NEW.scope_key !~ '^sha256:[0-9a-f]{64}$' OR
           NEW.scope_kind NOT IN ('TOKEN_WORKFLOW','TOKEN_SUB_SKILL','TOKEN_KNOWLEDGE',
'LEGACY_ESTIMATED_USD_TENANT','LEGACY_ESTIMATED_USD_PROJECT','LEGACY_ESTIMATED_USD_BUILD')
           OR (NEW.scope_kind LIKE 'TOKEN_%' AND (NEW.unit<>'TOKEN'
             OR NEW.reserved<>trunc(NEW.reserved) OR NEW.held<>trunc(NEW.held)
             OR NEW.consumed<>trunc(NEW.consumed)))
           OR (NEW.scope_kind LIKE 'LEGACY_%' AND NEW.unit<>'USD')
        THEN RAISE EXCEPTION 'exact quota source/unit/scope required'; END IF;
        IF TG_OP='INSERT' THEN
          IF NEW.state<>'HELD' OR NEW.transition_version<>1 OR NEW.held<>NEW.reserved
            OR NEW.consumed<>0 OR NEW.claim_id IS NOT NULL OR NEW.resolution_sha256 IS NOT NULL
            OR att.state NOT IN ('PREPARED','ADMITTED') THEN
            RAISE EXCEPTION 'invalid initial scoped quota hold'; END IF;
        ELSE
          IF NEW.transition_version<>OLD.transition_version+1 OR NEW.held>NEW.reserved
            OR (to_jsonb(NEW)-ARRAY['held','consumed','state','transition_version','claim_id',
              'resolution_sha256','updated_at','row_version']) IS DISTINCT FROM
              (to_jsonb(OLD)-ARRAY['held','consumed','state','transition_version','claim_id',
              'resolution_sha256','updated_at','row_version'])
            OR NOT ((OLD.state='HELD' AND NEW.state IN ('CLAIMED','RELEASED'))
              OR (OLD.state='CLAIMED' AND NEW.state IN ('CLAIMED','UNCERTAIN','RESOLVED'))
              OR (OLD.state='UNCERTAIN' AND NEW.state IN ('UNCERTAIN','RESOLVED')))
            OR (OLD.claim_id IS NOT NULL AND NEW.claim_id IS DISTINCT FROM OLD.claim_id)
            OR (NEW.state IN ('CLAIMED','UNCERTAIN') AND (NEW.claim_id IS NULL
              OR att.claim_id IS DISTINCT FROM NEW.claim_id
              OR att.state NOT IN ('CLAIMED','UNCERTAIN','OBSERVED')))
            OR (NEW.state IN ('CLAIMED','UNCERTAIN') AND NEW.held<>OLD.held)
            OR (NEW.state IN ('RESOLVED','RELEASED') AND NEW.held<>0)
            OR (NEW.state='RESOLVED' AND NEW.resolution_sha256 IS NULL)
          THEN RAISE EXCEPTION 'quota identity and uncertain exposure retained'; END IF;
        END IF;
        RETURN NEW;
      END IF;
      RAISE EXCEPTION 'unrecognized admission relation';
    END $$""")
    op.execute("""CREATE FUNCTION sbam.guard_admission_event() RETURNS trigger
      LANGUAGE plpgsql SET search_path=pg_catalog AS $$
      DECLARE att sbam.admission_attempts%ROWTYPE;
        quota sbam.scoped_quota_reservations%ROWTYPE; prior record;
        raw sbam.usage_observations%ROWTYPE; prior_version bigint;
      BEGIN
      IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'admission lifecycle evidence retained'; END IF;
      IF NEW.deleted_at IS NOT NULL OR NEW.sequence<1
        OR NEW.fingerprint !~ '^sha256:[0-9a-f]{64}$'
        OR NEW.evidence_sha256 !~ '^sha256:[0-9a-f]{64}$'
        OR NEW.quality NOT IN ('REPORTED','ESTIMATED','UNKNOWN','INCOMPLETE')
        OR NOT isfinite(NEW.recorded_at)
        OR NEW.operation_id='00000000-0000-0000-0000-000000000000'::uuid
      THEN RAISE EXCEPTION 'invalid retained admission event'; END IF;
      IF TG_TABLE_NAME='admission_attempt_events' THEN
        SELECT * INTO att FROM sbam.admission_attempts WHERE id=NEW.attempt_id;
        IF NOT FOUND OR NEW.sequence<>NEW.attempt_version OR
      NEW.attempt_version<>att.transition_version
          OR NEW.next_state<>att.state THEN RAISE EXCEPTION 'attempt event projection mismatch';
      END IF;
        IF NEW.sequence=1 THEN
          IF NEW.prior_state IS NOT NULL OR NEW.next_state<>'PREPARED' THEN
            RAISE EXCEPTION 'attempt must begin with retained preparation'; END IF;
        ELSE
          SELECT * INTO prior FROM sbam.admission_attempt_events
            WHERE attempt_id=NEW.attempt_id AND sequence=NEW.sequence-1;
          IF NOT FOUND OR NEW.prior_state IS DISTINCT FROM prior.next_state
            OR NEW.recorded_at<prior.recorded_at THEN
            RAISE EXCEPTION 'attempt lifecycle predecessor missing'; END IF;
        END IF;
        RETURN NEW;
      END IF;
      IF NEW.held_delta::text IN ('NaN','Infinity','-Infinity')
        OR NEW.consumed_delta::text IN ('NaN','Infinity','-Infinity')
        OR NEW.held_after::text IN ('NaN','Infinity','-Infinity')
        OR NEW.consumed_after::text IN ('NaN','Infinity','-Infinity') THEN
        RAISE EXCEPTION 'finite quota event quantities required'; END IF;
      SELECT * INTO quota FROM sbam.scoped_quota_reservations WHERE id=NEW.reservation_id;
      IF NOT FOUND OR NEW.sequence<>NEW.reservation_version
        OR NEW.reservation_version<>quota.transition_version OR NEW.next_state<>quota.state
        OR NEW.scope_key<>quota.scope_key OR NEW.scope_kind<>quota.scope_kind OR
      NEW.unit<>quota.unit
        OR NEW.held_after<>quota.held OR NEW.consumed_after<>quota.consumed
      THEN RAISE EXCEPTION 'quota event exact scope/projection mismatch'; END IF;
      IF NEW.sequence=1 THEN
        IF NEW.prior_state IS NOT NULL OR NEW.next_state<>'HELD' OR NEW.kind<>'RESERVE'
          OR NEW.held_delta<>quota.reserved OR NEW.consumed_delta<>0 THEN
          RAISE EXCEPTION 'quota must begin with retained reservation'; END IF;
      ELSE
        SELECT * INTO prior FROM sbam.scoped_quota_events
          WHERE reservation_id=NEW.reservation_id AND sequence=NEW.sequence-1;
        IF NOT FOUND OR NEW.prior_state IS DISTINCT FROM prior.next_state
          OR NEW.held_after<>prior.held_after+NEW.held_delta
          OR NEW.consumed_after<>prior.consumed_after+NEW.consumed_delta
          OR NEW.recorded_at<prior.recorded_at THEN
          RAISE EXCEPTION 'quota lifecycle predecessor/delta missing'; END IF;
      END IF;
      IF NEW.usage_observation_id IS NOT NULL THEN
        SELECT * INTO raw FROM sbam.usage_observations WHERE id=NEW.usage_observation_id;
        IF NOT FOUND OR raw.tenant_id IS DISTINCT FROM NEW.tenant_id
          OR raw.attempt_id IS DISTINCT FROM quota.attempt_id THEN
          RAISE EXCEPTION 'quota measurement is not the original scoped attempt'; END IF;
      END IF;
      IF NEW.usage_observation_id IS NOT NULL AND NEW.legacy_call_id IS NOT NULL THEN
        RAISE EXCEPTION 'one usage source, not duplicate old and new consumption'; END IF;
      IF NEW.quality IN ('UNKNOWN','INCOMPLETE') AND
        (NEW.consumed_delta<>0 OR NEW.held_delta<0) THEN
        RAISE EXCEPTION 'unknown usage cannot become zero or release exposure'; END IF;
      RETURN NEW;
    END $$""")
    op.execute("""CREATE FUNCTION sbam.check_admission_projection() RETURNS trigger
      LANGUAGE plpgsql SET search_path=pg_catalog AS $$
      DECLARE att sbam.admission_attempts%ROWTYPE;
        quota sbam.scoped_quota_reservations%ROWTYPE; latest record;
      BEGIN
      IF TG_TABLE_NAME IN ('admission_attempts','admission_attempt_events') THEN
        IF TG_TABLE_NAME='admission_attempts' THEN
          SELECT * INTO att FROM sbam.admission_attempts WHERE id=NEW.id;
        ELSE SELECT * INTO att FROM sbam.admission_attempts WHERE id=NEW.attempt_id; END IF;
        SELECT * INTO latest FROM sbam.admission_attempt_events WHERE attempt_id=att.id
          ORDER BY sequence DESC LIMIT 1;
        IF NOT FOUND OR latest.attempt_version<>att.transition_version OR
      latest.next_state<>att.state
        THEN RAISE EXCEPTION 'attempt cannot commit without exact retained event'; END IF;
      ELSE
        IF TG_TABLE_NAME='scoped_quota_reservations' THEN
          SELECT * INTO quota FROM sbam.scoped_quota_reservations WHERE id=NEW.id;
        ELSE SELECT * INTO quota FROM sbam.scoped_quota_reservations WHERE id=NEW.reservation_id;
      END IF;
        SELECT * INTO latest FROM sbam.scoped_quota_events WHERE reservation_id=quota.id
          ORDER BY sequence DESC LIMIT 1;
        IF NOT FOUND OR latest.reservation_version<>quota.transition_version OR
          latest.next_state<>quota.state OR latest.held_after<>quota.held
          OR latest.consumed_after<>quota.consumed THEN
          RAISE EXCEPTION 'quota cannot commit without exact retained event'; END IF;
      END IF;
      RETURN NULL;
    END $$""")
    for table in RELATIONS:
        event_table = table in ("admission_attempt_events", "scoped_quota_events")
        function = "guard_admission_event" if event_table else "guard_admission_foundation"
        op.execute(
            f"CREATE TRIGGER {table}_guard BEFORE INSERT OR UPDATE OR DELETE "
            f"ON sbam.{table} FOR EACH ROW EXECUTE FUNCTION sbam.{function}()"
        )
        op.execute(
            f"CREATE TRIGGER {table}_no_truncate BEFORE TRUNCATE "
            f"ON sbam.{table} FOR EACH STATEMENT EXECUTE FUNCTION sbam.{function}()"
        )
        if table in (
            "admission_attempts",
            "admission_attempt_events",
            "scoped_quota_reservations",
            "scoped_quota_events",
        ):
            op.execute(
                f"CREATE CONSTRAINT TRIGGER {table}_projection AFTER INSERT OR UPDATE "
                f"ON sbam.{table} DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
                "EXECUTE FUNCTION sbam.check_admission_projection()"
            )
    for name in FUNCTIONS:
        op.execute(f"REVOKE ALL ON FUNCTION sbam.{name}() FROM PUBLIC")


def downgrade() -> None:
    op.execute(
        "LOCK TABLE "
        + ",".join("sbam." + name for name in RELATIONS)
        + " IN ACCESS EXCLUSIVE MODE NOWAIT"
    )
    if op.get_bind().scalar(
        text("""SELECT EXISTS(SELECT 1 FROM sbam.account_admission_modes)
              OR EXISTS(SELECT 1 FROM sbam.admission_policy_snapshots)
              OR EXISTS(SELECT 1 FROM sbam.admission_invocations)
              OR EXISTS(SELECT 1 FROM sbam.admission_attempts)
              OR EXISTS(SELECT 1 FROM sbam.admission_attempt_events)
              OR EXISTS(SELECT 1 FROM sbam.scoped_quota_reservations)
              OR EXISTS(SELECT 1 FROM sbam.scoped_quota_events)""")
    ):
        raise RuntimeError("retained backend/attempt/quota history; nonempty downgrade refused")
    for name in reversed(RELATIONS):
        op.drop_table(name, schema="sbam")
    for name in FUNCTIONS:
        op.execute(f"DROP FUNCTION sbam.{name}()")
    op.drop_constraint(
        "uq_temporal_runs_tenant_id_project_id_id", "temporal_runs", schema="sbam", type_="unique"
    )


RELATIONS = (
    "account_admission_modes",
    "admission_policy_snapshots",
    "admission_invocations",
    "admission_attempts",
    "admission_attempt_events",
    "scoped_quota_reservations",
    "scoped_quota_events",
)
TABLES = (
    """CREATE TABLE sbam.account_admission_modes (
    financial_account_id UUID NOT NULL,
    mode VARCHAR(16) NOT NULL,
    generation BIGINT NOT NULL,
    rollout_sha256 VARCHAR(71) NOT NULL,
    audit_id UUID NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    changed_at TIMESTAMP WITH TIME ZONE NOT NULL,
    CONSTRAINT pk_account_admission_modes PRIMARY KEY (financial_account_id),
    CONSTRAINT ck_account_admission_modes_mode_valid CHECK (mode IN
      ('LEGACY','QUIESCED','FINANCIAL')),
    CONSTRAINT ck_account_admission_modes_generation_clock_valid CHECK (generation>=1 AND
      changed_at>=created_at),
    CONSTRAINT fk_account_admission_modes_financial_account_id_financi_ddda FOREIGN
      KEY(financial_account_id) REFERENCES sbam.financial_accounts (id) ON DELETE RESTRICT,
    CONSTRAINT uq_account_admission_modes_audit_id UNIQUE (audit_id),
    CONSTRAINT fk_account_admission_modes_audit_id_audit_log FOREIGN KEY(audit_id) REFERENCES
      sbam.audit_log (id) ON DELETE RESTRICT
)""",
    """CREATE TABLE sbam.admission_policy_snapshots (
    cap_source_id UUID,
    cap_source_version BIGINT NOT NULL,
    fingerprint VARCHAR(71) NOT NULL,
    policy_document JSONB NOT NULL,
    captured_at TIMESTAMP WITH TIME ZONE NOT NULL,
    project_id UUID NOT NULL,
    id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    created_by VARCHAR(255),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    row_version INTEGER NOT NULL CONSTRAINT ck_admission_policy_snapshots_row_version_positive
      CHECK (row_version >= 1),
    deleted_at TIMESTAMP WITH TIME ZONE,
    CONSTRAINT pk_admission_policy_snapshots PRIMARY KEY (id),
    CONSTRAINT uq_admission_policy_snapshots_tenant_id_project_id_id UNIQUE (tenant_id,
      project_id, id),
    CONSTRAINT uq_admission_policy_snapshots_tenant_id_project_id_fingerprint UNIQUE
      (tenant_id, project_id, fingerprint),
    CONSTRAINT ck_admission_policy_snapshots_source_version_valid CHECK ((cap_source_id IS
      NULL AND cap_source_version=0) OR (cap_source_id IS NOT NULL AND
      cap_source_version>=1)),
    CONSTRAINT fk_admission_policy_snapshots_tenant_project FOREIGN KEY(tenant_id, project_id)
      REFERENCES sbam.projects (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_admission_policy_snapshots_tenant_id_tenants FOREIGN KEY(tenant_id)
      REFERENCES sbam.tenants (id) ON DELETE RESTRICT
)""",
    """CREATE INDEX ix_admission_policy_snapshots_project_id ON sbam.admission_policy_snapshots
      (project_id)""",
    """CREATE INDEX ix_admission_policy_snapshots_tenant_id ON sbam.admission_policy_snapshots
      (tenant_id)""",
    """CREATE TABLE sbam.admission_invocations (
    logical_command_key VARCHAR(71) NOT NULL,
    call_slot VARCHAR(128) NOT NULL,
    financial_account_id UUID NOT NULL,
    backend VARCHAR(16) NOT NULL,
    mode_generation BIGINT NOT NULL,
    execution_id UUID,
    user_id UUID,
    request_sha256 VARCHAR(71) NOT NULL,
    prompt_sha256 VARCHAR(71) NOT NULL,
    schema_sha256 VARCHAR(71) NOT NULL,
    routing_sha256 VARCHAR(71) NOT NULL,
    source_ref_sha256 VARCHAR(71) NOT NULL,
    project_id UUID NOT NULL,
    id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    created_by VARCHAR(255),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    row_version INTEGER NOT NULL CONSTRAINT ck_admission_invocations_row_version_positive
      CHECK (row_version >= 1),
    deleted_at TIMESTAMP WITH TIME ZONE,
    CONSTRAINT pk_admission_invocations PRIMARY KEY (id),
    CONSTRAINT uq_admission_invocations_tenant_id_project_id_id UNIQUE (tenant_id, project_id,
      id),
    CONSTRAINT uq_admission_invocations_tenant_id_project_id_logical_c_93c7 UNIQUE (tenant_id,
      project_id, logical_command_key, call_slot),
    CONSTRAINT ck_admission_invocations_backend_valid CHECK (backend IN ('LEGACY','FINANCIAL')
      AND mode_generation>=1),
    CONSTRAINT fk_admission_invocations_execution_scope FOREIGN KEY(tenant_id, project_id,
      execution_id) REFERENCES sbam.temporal_runs (tenant_id, project_id, id) ON DELETE
      RESTRICT,
    CONSTRAINT fk_admission_invocations_user_scope FOREIGN KEY(tenant_id, user_id) REFERENCES
      sbam.users (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_admission_invocations_tenant_project FOREIGN KEY(tenant_id, project_id)
      REFERENCES sbam.projects (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_admission_invocations_tenant_id_tenants FOREIGN KEY(tenant_id) REFERENCES
      sbam.tenants (id) ON DELETE RESTRICT,
    CONSTRAINT fk_admission_invocations_financial_account_id_financial_b9ba FOREIGN
      KEY(financial_account_id) REFERENCES sbam.financial_accounts (id) ON DELETE RESTRICT
)""",
    """CREATE INDEX ix_admission_invocations_project_id ON sbam.admission_invocations
      (project_id)""",
    """CREATE INDEX ix_admission_invocations_tenant_id ON sbam.admission_invocations (tenant_id)""",
    """CREATE TABLE sbam.admission_attempts (
    invocation_id UUID NOT NULL,
    ordinal BIGINT NOT NULL,
    policy_snapshot_id UUID NOT NULL,
    dispatch_id UUID,
    financial_reservation_id UUID,
    request_sha256 VARCHAR(71) NOT NULL,
    authority_ref_sha256 VARCHAR(71) NOT NULL,
    original_fence_sha256 VARCHAR(71) NOT NULL,
    state VARCHAR(16) NOT NULL,
    transition_version BIGINT NOT NULL,
    claim_id UUID,
    prepared_at TIMESTAMP WITH TIME ZONE NOT NULL,
    admitted_at TIMESTAMP WITH TIME ZONE,
    claimed_at TIMESTAMP WITH TIME ZONE,
    observed_at TIMESTAMP WITH TIME ZONE,
    changed_at TIMESTAMP WITH TIME ZONE NOT NULL,
    project_id UUID NOT NULL,
    id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    created_by VARCHAR(255),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    row_version INTEGER NOT NULL CONSTRAINT ck_admission_attempts_row_version_positive CHECK
      (row_version >= 1),
    deleted_at TIMESTAMP WITH TIME ZONE,
    CONSTRAINT pk_admission_attempts PRIMARY KEY (id),
    CONSTRAINT uq_admission_attempts_tenant_id_project_id_id UNIQUE (tenant_id, project_id,
      id),
    CONSTRAINT uq_admission_attempts_invocation_id_ordinal UNIQUE (invocation_id, ordinal),
    CONSTRAINT ck_admission_attempts_ordinal_version_valid CHECK (ordinal>=1 AND
      transition_version>=1),
    CONSTRAINT ck_admission_attempts_state_valid CHECK (state IN
      ('PREPARED','ADMITTED','CLAIMED','OBSERVED','UNCERTAIN','REFUSED','CANCELLED')),
    CONSTRAINT ck_admission_attempts_exact_dispatch_id CHECK (dispatch_id IS NULL OR
      dispatch_id=id),
    CONSTRAINT ck_admission_attempts_claim_state_valid CHECK ((state IN
      ('CLAIMED','OBSERVED','UNCERTAIN') AND claim_id IS NOT NULL) OR (state IN
      ('PREPARED','ADMITTED','REFUSED','CANCELLED') AND claim_id IS NULL)),
    CONSTRAINT fk_admission_attempts_invocation_scope FOREIGN KEY(tenant_id, project_id,
      invocation_id) REFERENCES sbam.admission_invocations (tenant_id, project_id, id) ON
      DELETE RESTRICT,
    CONSTRAINT fk_admission_attempts_policy_snapshot_scope FOREIGN KEY(tenant_id, project_id,
      policy_snapshot_id) REFERENCES sbam.admission_policy_snapshots (tenant_id, project_id,
      id) ON DELETE RESTRICT,
    CONSTRAINT fk_admission_attempts_tenant_project FOREIGN KEY(tenant_id, project_id)
      REFERENCES sbam.projects (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_admission_attempts_tenant_id_tenants FOREIGN KEY(tenant_id) REFERENCES
      sbam.tenants (id) ON DELETE RESTRICT,
    CONSTRAINT uq_admission_attempts_dispatch_id UNIQUE (dispatch_id),
    CONSTRAINT fk_admission_attempts_dispatch_id_dispatch_price_bindings FOREIGN
      KEY(dispatch_id) REFERENCES sbam.dispatch_price_bindings (attempt_id) ON DELETE
      RESTRICT,
    CONSTRAINT uq_admission_attempts_financial_reservation_id UNIQUE
      (financial_reservation_id),
    CONSTRAINT fk_admission_attempts_financial_reservation_id_financia_9cf5 FOREIGN
      KEY(financial_reservation_id) REFERENCES sbam.financial_reservations (id) ON DELETE
      RESTRICT
)""",
    """CREATE INDEX ix_admission_attempts_project_id ON sbam.admission_attempts (project_id)""",
    """CREATE INDEX ix_admission_attempts_scope_state ON sbam.admission_attempts (tenant_id,
      project_id, state, id)""",
    """CREATE INDEX ix_admission_attempts_tenant_id ON sbam.admission_attempts (tenant_id)""",
    """CREATE TABLE sbam.admission_attempt_events (
    attempt_id UUID NOT NULL,
    sequence BIGINT NOT NULL,
    operation_id UUID NOT NULL,
    attempt_version BIGINT NOT NULL,
    prior_state VARCHAR(16),
    next_state VARCHAR(16) NOT NULL,
    fingerprint VARCHAR(71) NOT NULL,
    evidence_sha256 VARCHAR(71) NOT NULL,
    quality VARCHAR(16) NOT NULL,
    recorded_at TIMESTAMP WITH TIME ZONE NOT NULL,
    project_id UUID NOT NULL,
    id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    created_by VARCHAR(255),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    row_version INTEGER NOT NULL CONSTRAINT ck_admission_attempt_events_row_version_positive
      CHECK (row_version >= 1),
    deleted_at TIMESTAMP WITH TIME ZONE,
    CONSTRAINT pk_admission_attempt_events PRIMARY KEY (id),
    CONSTRAINT uq_admission_attempt_events_tenant_id_project_id_id UNIQUE (tenant_id,
      project_id, id),
    CONSTRAINT uq_admission_attempt_events_attempt_id_sequence UNIQUE (attempt_id, sequence),
    CONSTRAINT uq_admission_attempt_events_attempt_id_operation_id UNIQUE (attempt_id,
      operation_id),
    CONSTRAINT ck_admission_attempt_events_sequence_valid CHECK (sequence>=1 AND
      attempt_version>=1),
    CONSTRAINT fk_admission_attempt_events_attempt_scope FOREIGN KEY(tenant_id, project_id,
      attempt_id) REFERENCES sbam.admission_attempts (tenant_id, project_id, id) ON DELETE
      RESTRICT,
    CONSTRAINT fk_admission_attempt_events_tenant_project FOREIGN KEY(tenant_id, project_id)
      REFERENCES sbam.projects (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_admission_attempt_events_tenant_id_tenants FOREIGN KEY(tenant_id) REFERENCES
      sbam.tenants (id) ON DELETE RESTRICT
)""",
    """CREATE INDEX ix_admission_attempt_events_project_id ON sbam.admission_attempt_events
      (project_id)""",
    """CREATE INDEX ix_admission_attempt_events_tenant_id ON sbam.admission_attempt_events
      (tenant_id)""",
    """CREATE TABLE sbam.scoped_quota_reservations (
    attempt_id UUID NOT NULL,
    policy_snapshot_id UUID NOT NULL,
    scope_kind VARCHAR(40) NOT NULL,
    scope_key VARCHAR(71) NOT NULL,
    unit VARCHAR(8) NOT NULL,
    reserved NUMERIC(38, 12) NOT NULL,
    held NUMERIC(38, 12) NOT NULL,
    consumed NUMERIC(38, 12) NOT NULL,
    state VARCHAR(16) NOT NULL,
    transition_version BIGINT NOT NULL,
    claim_id UUID,
    resolution_sha256 VARCHAR(71),
    project_id UUID NOT NULL,
    id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    created_by VARCHAR(255),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    row_version INTEGER NOT NULL CONSTRAINT ck_scoped_quota_reservations_row_version_positive
      CHECK (row_version >= 1),
    deleted_at TIMESTAMP WITH TIME ZONE,
    CONSTRAINT pk_scoped_quota_reservations PRIMARY KEY (id),
    CONSTRAINT uq_scoped_quota_reservations_tenant_id_project_id_id UNIQUE (tenant_id,
      project_id, id),
    CONSTRAINT uq_scoped_quota_reservations_attempt_id_scope_kind UNIQUE (attempt_id,
      scope_kind),
    CONSTRAINT ck_scoped_quota_reservations_projection_valid CHECK (reserved>=0 AND held>=0
      AND consumed>=0 AND transition_version>=1),
    CONSTRAINT ck_scoped_quota_reservations_unit_valid CHECK (unit IN ('TOKEN','USD')),
    CONSTRAINT ck_scoped_quota_reservations_state_valid CHECK (state IN
      ('HELD','CLAIMED','UNCERTAIN','RESOLVED','RELEASED')),
    CONSTRAINT fk_scoped_quota_reservations_attempt_scope FOREIGN KEY(tenant_id, project_id,
      attempt_id) REFERENCES sbam.admission_attempts (tenant_id, project_id, id) ON DELETE
      RESTRICT,
    CONSTRAINT fk_scoped_quota_reservations_policy_snapshot_scope FOREIGN KEY(tenant_id,
      project_id, policy_snapshot_id) REFERENCES sbam.admission_policy_snapshots (tenant_id,
      project_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_scoped_quota_reservations_tenant_project FOREIGN KEY(tenant_id, project_id)
      REFERENCES sbam.projects (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_scoped_quota_reservations_tenant_id_tenants FOREIGN KEY(tenant_id)
      REFERENCES sbam.tenants (id) ON DELETE RESTRICT
)""",
    """CREATE INDEX ix_scoped_quota_reservations_project_id ON sbam.scoped_quota_reservations
      (project_id)""",
    """CREATE INDEX ix_scoped_quota_reservations_scope_state ON sbam.scoped_quota_reservations
      (tenant_id, scope_kind, scope_key, state)""",
    """CREATE INDEX ix_scoped_quota_reservations_tenant_id ON sbam.scoped_quota_reservations
      (tenant_id)""",
    """CREATE TABLE sbam.scoped_quota_events (
    reservation_id UUID NOT NULL,
    sequence BIGINT NOT NULL,
    operation_id UUID NOT NULL,
    reservation_version BIGINT NOT NULL,
    scope_kind VARCHAR(40) NOT NULL,
    scope_key VARCHAR(71) NOT NULL,
    unit VARCHAR(8) NOT NULL,
    kind VARCHAR(16) NOT NULL,
    prior_state VARCHAR(16),
    next_state VARCHAR(16) NOT NULL,
    held_delta NUMERIC(38, 12) NOT NULL,
    consumed_delta NUMERIC(38, 12) NOT NULL,
    held_after NUMERIC(38, 12) NOT NULL,
    consumed_after NUMERIC(38, 12) NOT NULL,
    usage_observation_id UUID,
    legacy_call_id UUID,
    fingerprint VARCHAR(71) NOT NULL,
    quality VARCHAR(16) NOT NULL,
    evidence_sha256 VARCHAR(71) NOT NULL,
    recorded_at TIMESTAMP WITH TIME ZONE NOT NULL,
    project_id UUID NOT NULL,
    id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    created_by VARCHAR(255),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    row_version INTEGER NOT NULL CONSTRAINT ck_scoped_quota_events_row_version_positive CHECK
      (row_version >= 1),
    deleted_at TIMESTAMP WITH TIME ZONE,
    CONSTRAINT pk_scoped_quota_events PRIMARY KEY (id),
    CONSTRAINT uq_scoped_quota_events_tenant_id_project_id_id UNIQUE (tenant_id, project_id,
      id),
    CONSTRAINT uq_scoped_quota_events_reservation_id_sequence UNIQUE (reservation_id,
      sequence),
    CONSTRAINT uq_scoped_quota_events_reservation_id_operation_id UNIQUE (reservation_id,
      operation_id),
    CONSTRAINT uq_scoped_quota_events_reservation_id_usage_observation_id UNIQUE
      (reservation_id, usage_observation_id),
    CONSTRAINT uq_scoped_quota_events_reservation_id_legacy_call_id UNIQUE (reservation_id,
      legacy_call_id),
    CONSTRAINT ck_scoped_quota_events_projection_valid CHECK (sequence>=1 AND
      reservation_version>=1 AND held_after>=0 AND consumed_after>=0),
    CONSTRAINT fk_scoped_quota_events_reservation_scope FOREIGN KEY(tenant_id, project_id,
      reservation_id) REFERENCES sbam.scoped_quota_reservations (tenant_id, project_id, id) ON
      DELETE RESTRICT,
    CONSTRAINT fk_scoped_quota_events_legacy_call_scope FOREIGN KEY(tenant_id, project_id,
      legacy_call_id) REFERENCES sbam.llm_calls (tenant_id, project_id, id) ON DELETE
      RESTRICT,
    CONSTRAINT fk_scoped_quota_events_tenant_project FOREIGN KEY(tenant_id, project_id)
      REFERENCES sbam.projects (tenant_id, id) ON DELETE RESTRICT,
    CONSTRAINT fk_scoped_quota_events_tenant_id_tenants FOREIGN KEY(tenant_id) REFERENCES
      sbam.tenants (id) ON DELETE RESTRICT,
    CONSTRAINT fk_scoped_quota_events_usage_observation_id_usage_observations FOREIGN
      KEY(usage_observation_id) REFERENCES sbam.usage_observations (id) ON DELETE RESTRICT
)""",
    """CREATE INDEX ix_scoped_quota_events_project_id ON sbam.scoped_quota_events (project_id)""",
    """CREATE INDEX ix_scoped_quota_events_scope_recorded ON sbam.scoped_quota_events (tenant_id,
      scope_kind, scope_key, recorded_at, id)""",
    """CREATE INDEX ix_scoped_quota_events_tenant_id ON sbam.scoped_quota_events (tenant_id)""",
)
