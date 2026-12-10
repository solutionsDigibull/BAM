"""Frozen-source SQL provider for disabled0096. No execution, role installation or grants.

Private finance commands still require the authenticated outer component and real enrolled
source verification. Hash/receipt constructors are not verification; generic LOGINs must
never receive EXECUTE or raw DML. Migration snapshots these strings, never imports them.
"""

GUARD = r"""CREATE FUNCTION bam_finance.guard_terminal_evidence() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE item record; aid uuid; audit sbam.audit_log%ROWTYPE;
  created_at timestamptz; last_generation bigint;
  hold sbam.financial_reservations%ROWTYPE; budget sbam.financial_budgets%ROWTYPE;
BEGIN
  IF TG_OP IN ('DELETE','TRUNCATE') THEN
    RAISE EXCEPTION 'terminal evidence retained';
  END IF;
  IF TG_OP='UPDATE' AND TG_TABLE_NAME<>'financial_verifier_enrollments' THEN
    RAISE EXCEPTION 'terminal evidence immutable';
  END IF;
  FOR item IN SELECT key,value FROM jsonb_each_text(to_jsonb(NEW)) LOOP
    IF (right(item.key,7)='_sha256' OR right(item.key,12)='_fingerprint')
      AND item.value IS NOT NULL AND item.value !~ '^sha256:[0-9a-f]{64}$' THEN
      RAISE EXCEPTION 'invalid terminal evidence digest'; END IF;
    IF (right(item.key,3)='_at' OR item.key IN ('valid_from','valid_until'))
      AND item.value IS NOT NULL AND NOT isfinite(item.value::timestamptz) THEN
      RAISE EXCEPTION 'finite terminal clock required'; END IF;
    IF (item.key='id' OR right(item.key,3)='_id')
      AND item.value='00000000-0000-0000-0000-000000000000' THEN
      RAISE EXCEPTION 'zero terminal identity refused'; END IF;
    IF item.key IN ('key_version','verifier_kind') AND
      (item.value='' OR item.value<>btrim(item.value) OR item.value ~ '[[:cntrl:]]'
       OR octet_length(item.value)>CASE WHEN item.key='key_version' THEN 160 ELSE 128 END) THEN
      RAISE EXCEPTION 'exact bounded nonsecret verifier identifier required'; END IF;
    IF item.key IN ('actual_total','target_amount')
      AND item.value IN ('NaN','Infinity','-Infinity') THEN
      RAISE EXCEPTION 'finite exact terminal amount required'; END IF;
  END LOOP;
  IF TG_TABLE_NAME IN ('financial_verifier_enrollments','financial_terminal_resolutions',
                      'financial_resolution_conflicts') THEN aid=NEW.financial_account_id;
  ELSIF TG_TABLE_NAME='financial_resolution_outbox' THEN
    IF NEW.conflict_id IS NOT NULL THEN
      SELECT financial_account_id INTO aid FROM sbam.financial_resolution_conflicts
        WHERE id=NEW.conflict_id;
    ELSE
      SELECT financial_account_id INTO aid FROM sbam.financial_terminal_resolutions
        WHERE id=NEW.resolution_id;
    END IF;
  ELSE
    SELECT financial_account_id INTO aid FROM sbam.financial_terminal_resolutions
      WHERE id=NEW.resolution_id;
  END IF;
  PERFORM 1 FROM sbam.financial_accounts WHERE id=aid FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'original financial account missing'; END IF;
  IF TG_TABLE_NAME='financial_verifier_enrollments' THEN
    IF TG_OP='INSERT' THEN
      SELECT coalesce(max(generation),0) INTO last_generation
        FROM sbam.financial_verifier_enrollments WHERE authority_id=NEW.authority_id;
      IF NEW.generation<>last_generation+1 OR EXISTS(
        SELECT 1 FROM sbam.financial_verifier_enrollments WHERE authority_id=NEW.authority_id
          AND financial_account_id<>NEW.financial_account_id) THEN
        RAISE EXCEPTION 'monotonic account-bound verifier generation required'; END IF;
      IF NEW.retired_at IS NOT NULL OR NEW.retirement_audit_id IS NOT NULL THEN
        RAISE EXCEPTION 'enrollment cannot begin retired'; END IF;
      SELECT * INTO audit FROM sbam.audit_log WHERE id=NEW.audit_id;
      IF NOT FOUND OR audit.tenant_id IS NOT NULL OR audit.action<>'FINANCE_VERIFIER_ENROLLED'
        OR audit.entity_type<>'financial_verifier_enrollments'
        OR audit.entity_id IS DISTINCT FROM NEW.authority_id::text||':'||NEW.generation::text THEN
        RAISE EXCEPTION 'exact operator enrollment audit required'; END IF;
    ELSE
      SELECT at INTO created_at FROM sbam.audit_log WHERE id=OLD.audit_id;
      IF created_at IS NULL OR OLD.retired_at IS NOT NULL OR NEW.retired_at IS NULL
        OR NEW.retired_at<created_at OR NEW.retired_at>clock_timestamp()
        OR (to_jsonb(NEW)-ARRAY['retired_at','retirement_audit_id']) IS DISTINCT FROM
           (to_jsonb(OLD)-ARRAY['retired_at','retirement_audit_id']) THEN
        RAISE EXCEPTION 'enrollment identity immutable; retirement terminal'; END IF;
      SELECT * INTO audit FROM sbam.audit_log WHERE id=NEW.retirement_audit_id;
      IF NOT FOUND OR audit.tenant_id IS NOT NULL OR audit.action<>'FINANCE_VERIFIER_RETIRED'
        OR audit.entity_type<>'financial_verifier_enrollments'
        OR audit.entity_id IS DISTINCT FROM NEW.authority_id::text||':'||NEW.generation::text THEN
        RAISE EXCEPTION 'exact operator retirement audit required'; END IF;
    END IF;
  ELSIF TG_TABLE_NAME='financial_resolution_conflicts' THEN
    SELECT * INTO hold FROM sbam.financial_reservations WHERE id=NEW.reservation_id;
    SELECT * INTO budget FROM sbam.financial_budgets WHERE id=hold.budget_id;
    IF budget.financial_account_id IS DISTINCT FROM aid OR NEW.reason NOT IN
      ('OPERATION_CHANGED','RESERVATION_ALREADY_RESOLVED','STALE_CAPTURE','VERIFIER_MISMATCH') THEN
      RAISE EXCEPTION 'exact scoped resolution quarantine required'; END IF;
  END IF;
  RETURN NEW;
END $$"""

VALIDATE = r"""CREATE FUNCTION bam_finance.validate_resolution_v1(p_id uuid,p_applied boolean)
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE receipt sbam.financial_terminal_resolutions%ROWTYPE;
  hold sbam.financial_reservations%ROWTYPE; budget sbam.financial_budgets%ROWTYPE;
  enrollment sbam.financial_verifier_enrollments%ROWTYPE;
  dispatch sbam.dispatch_price_bindings%ROWTYPE; inv sbam.admission_invocations%ROWTYPE;
  previous sbam.financial_budget_events%ROWTYPE;
  now_at timestamptz; first_at timestamptz; n bigint; m bigint; payload text; digest text;
BEGIN
  first_at=clock_timestamp();
  IF p_applied IS NULL THEN RAISE EXCEPTION 'explicit resolution phase required'; END IF;
  IF current_setting('transaction_isolation')<>'read committed' THEN
    RAISE EXCEPTION 'terminal command requires reviewed read committed protocol'; END IF;
  SELECT * INTO receipt FROM sbam.financial_terminal_resolutions WHERE id=p_id;
  IF NOT FOUND THEN RAISE EXCEPTION 'retained terminal receipt missing'; END IF;
  PERFORM 1 FROM sbam.financial_accounts WHERE id=receipt.financial_account_id FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'financial account missing'; END IF;
  SELECT * INTO budget FROM sbam.financial_budgets WHERE id=receipt.budget_id FOR UPDATE;
  IF NOT FOUND OR budget.financial_account_id<>receipt.financial_account_id THEN
    RAISE EXCEPTION 'terminal budget binding mismatch'; END IF;
  SELECT * INTO enrollment FROM sbam.financial_verifier_enrollments
    WHERE authority_id=receipt.authority_id AND generation=receipt.enrollment_generation FOR SHARE;
  now_at=clock_timestamp();
  IF NOT FOUND OR enrollment.financial_account_id<>receipt.financial_account_id
    OR NOT enrollment.can_terminal OR enrollment.retired_at IS NOT NULL
    OR enrollment.key_version<>receipt.key_version
    OR NOT(enrollment.valid_from<=receipt.verified_at AND receipt.verified_at<=now_at
      AND now_at<least(enrollment.valid_until,receipt.valid_until))
    OR receipt.valid_until>receipt.verified_at+interval '60 seconds' THEN
    RAISE EXCEPTION 'current enrolled terminal authority and postwait freshness required'; END IF;
  SELECT * INTO hold FROM sbam.financial_reservations WHERE id=receipt.reservation_id FOR UPDATE;
  IF NOT FOUND OR hold.budget_id<>budget.id OR hold.dispatch_id<>receipt.dispatch_id
    OR hold.claim_id IS DISTINCT FROM receipt.claim_id
    OR (NOT p_applied AND (hold.state<>receipt.expected_reservation_state
      OR hold.revision<>receipt.expected_reservation_revision
      OR budget.revision<>receipt.expected_budget_revision))
    OR (p_applied AND (hold.state<>'RESOLVED'
      OR hold.revision<>receipt.expected_reservation_revision+1)) THEN
    RAISE EXCEPTION 'terminal claim/revision differs from serialized capture'; END IF;
  SELECT * INTO previous FROM sbam.financial_budget_events
    WHERE reservation_id=hold.id AND reservation_revision=receipt.expected_reservation_revision;
  IF NOT FOUND OR previous.next_state<>receipt.expected_reservation_state THEN
    RAISE EXCEPTION 'claimed financial predecessor missing'; END IF;
  SELECT * INTO dispatch FROM sbam.dispatch_price_bindings WHERE attempt_id=receipt.dispatch_id;
  SELECT * INTO inv FROM sbam.admission_invocations WHERE id=receipt.invocation_id;
  IF inv.id IS NULL OR dispatch.attempt_id IS NULL
    OR inv.financial_account_id<>receipt.financial_account_id
    OR dispatch.financial_account_id<>receipt.financial_account_id
    OR inv.backend<>'FINANCIAL' OR inv.tenant_id IS DISTINCT FROM hold.tenant_id THEN
    RAISE EXCEPTION 'original financial invocation/dispatch lineage mismatch'; END IF;
  IF EXISTS(SELECT 1 FROM sbam.expense_postings p JOIN sbam.expense_events e ON e.id=p.event_id
    WHERE e.financial_account_id=budget.financial_account_id AND e.currency=budget.currency
      AND NOT EXISTS(SELECT 1 FROM sbam.financial_budget_events applied
        WHERE applied.budget_id=budget.id AND applied.posting_id=p.id)) THEN
    RAISE EXCEPTION 'complete retained ledger reconciliation required'; END IF;
  IF jsonb_typeof(dispatch.attribution)<>'array' OR jsonb_array_length(dispatch.attribution)<>5
    OR dispatch.attribution->>0 IS DISTINCT FROM inv.tenant_id::text
    OR dispatch.attribution->>1 IS DISTINCT FROM inv.project_id::text
    OR dispatch.attribution->>2 IS DISTINCT FROM inv.user_id::text
    OR dispatch.attribution->>3 IS DISTINCT FROM inv.execution_id::text
    OR dispatch.attribution->>4 IS DISTINCT FROM dispatch.attempt_id::text THEN
    RAISE EXCEPTION 'exact immutable invocation attribution required'; END IF;
  SELECT '['||to_json('bam.finance-dispatch/v1'::text)::text||','||
    to_json(inv.id::text)::text||','||to_json(dispatch.attempt_id::text)::text||','||
    to_json(a.request_sha256)::text||','||to_json(inv.mode_generation::text)::text||','||
    replace(dispatch.attribution::text,' ','')||','||
    to_json(dispatch.financial_account_id::text)::text||','||
    to_json(dispatch.price_version_id::text)::text||','||to_json(dispatch.price_fingerprint)::text||','||
    to_json(dispatch.model)::text||','||
    to_json(to_char(dispatch.pricing_at AT TIME ZONE 'UTC',
      'YYYY-MM-DD"T"HH24:MI:SS.US')||'+00:00')::text||']'
    INTO payload FROM sbam.admission_attempts a
    WHERE a.id=receipt.dispatch_id AND a.invocation_id=inv.id;
  IF NOT FOUND OR 'sha256:'||encode(sha256(convert_to(payload,'UTF8')),'hex')
    <>receipt.dispatch_fingerprint THEN RAISE EXCEPTION 'original dispatch hash mismatch'; END IF;
  SELECT jsonb_build_array('bam.financial-reservation/v1',hold.id::text,budget.id::text,
    budget.financial_account_id::text,hold.dispatch_id::text,budget.currency,
    (hold.amount*1000000000000)::numeric(38,0)::text,dispatch.price_fingerprint,
    budget.policy_sha256,dispatch.attribution)::text INTO payload;
  IF 'sha256:'||encode(sha256(convert_to(replace(payload,' ',''),'UTF8')),'hex')
    <>hold.admission_sha256 THEN RAISE EXCEPTION 'original admission hash mismatch'; END IF;
  SELECT count(*),coalesce(max(ordinal),0) INTO n,m FROM sbam.admission_attempts
    WHERE invocation_id=inv.id;
  IF n<>receipt.census_count OR m<>n OR n NOT BETWEEN 1 AND 100 THEN
    RAISE EXCEPTION 'complete bounded invocation census required'; END IF;
  IF (SELECT count(*) FROM sbam.financial_resolution_attempts WHERE resolution_id=p_id)<>n
    OR EXISTS(SELECT 1 FROM sbam.admission_attempts a
      LEFT JOIN sbam.financial_resolution_attempts c ON c.resolution_id=p_id AND c.attempt_id=a.id
      LEFT JOIN sbam.financial_reservations h ON h.id=c.reservation_id
      WHERE a.invocation_id=inv.id AND (c.attempt_id IS NULL OR c.ordinal<>a.ordinal
        OR c.attempt_revision<>a.transition_version OR c.request_sha256<>a.request_sha256
        OR c.claim_id IS DISTINCT FROM a.claim_id
        OR c.reservation_id IS DISTINCT FROM a.financial_reservation_id
        OR (c.reservation_id IS NOT NULL AND (h.dispatch_id IS DISTINCT FROM a.id
          OR h.budget_id IS DISTINCT FROM budget.id OR h.claim_id IS DISTINCT FROM c.claim_id
          OR h.revision<>c.reservation_revision+
            CASE WHEN p_applied AND h.id=receipt.reservation_id THEN 1 ELSE 0 END))
        OR (c.closure='VERIFIED_UNSENT' AND (a.state NOT IN ('REFUSED','CANCELLED')
          OR a.claim_id IS NOT NULL OR (h.id IS NOT NULL AND h.state<>'RELEASED')))
        OR (c.closure IN ('VERIFIED_FINAL','VERIFIED_ZERO') AND
          (a.state NOT IN ('CLAIMED','UNCERTAIN','OBSERVED') OR a.claim_id IS NULL)) ))
    OR EXISTS(SELECT 1 FROM sbam.financial_resolution_attempts c
      JOIN sbam.admission_attempts a ON a.id=c.attempt_id
      WHERE c.resolution_id=p_id AND a.invocation_id<>inv.id) THEN
    RAISE EXCEPTION 'missing/unknown/changed invocation attempt closure'; END IF;
  IF NOT EXISTS(SELECT 1 FROM sbam.financial_resolution_attempts c WHERE c.resolution_id=p_id
    AND c.attempt_id=receipt.dispatch_id AND c.reservation_id=hold.id
    AND c.reservation_revision=receipt.expected_reservation_revision
    AND c.claim_id=receipt.claim_id AND c.reconciliation_sha256=receipt.reconciliation_sha256
    AND c.closure=CASE WHEN receipt.status='VERIFIED_ZERO' THEN 'VERIFIED_ZERO'
                      ELSE 'VERIFIED_FINAL' END) THEN
    RAISE EXCEPTION 'target hold is not the original invocation closure'; END IF;
  SELECT jsonb_build_array('bam.invocation-reconciliation/v1',inv.id::text,receipt.census_count,
    jsonb_agg(jsonb_build_array(c.attempt_id::text,c.ordinal,c.attempt_revision,c.request_sha256,
      c.closure,c.reservation_id::text,c.reservation_revision,c.claim_id::text,
      c.reconciliation_sha256) ORDER BY c.ordinal))::text INTO payload
    FROM sbam.financial_resolution_attempts c WHERE c.resolution_id=p_id;
  -- This array contains ONLY fixed ASCII namespace/enums, UUIDs, hashes, integers and NULL;
  -- no free-text/user field. Whitespace removal is therefore an exact canonical encoding.
  digest='sha256:'||encode(sha256(convert_to(replace(payload,' ',''),'UTF8')),'hex');
  IF digest<>receipt.census_sha256 THEN RAISE EXCEPTION 'census fingerprint mismatch'; END IF;
  SELECT count(*) INTO n FROM sbam.expense_events e
    WHERE e.financial_account_id=budget.financial_account_id AND e.currency=budget.currency
      AND e.attribution=dispatch.attribution;
  IF n>100 OR (SELECT count(*) FROM sbam.financial_resolution_effects WHERE resolution_id=p_id)<>n
    OR EXISTS(SELECT 1 FROM sbam.expense_events e
      LEFT JOIN sbam.financial_resolution_effects c ON c.resolution_id=p_id
        AND c.economic_event_id=e.id
      LEFT JOIN sbam.expense_postings p ON p.id=c.posting_id
      WHERE e.financial_account_id=budget.financial_account_id AND e.currency=budget.currency
        AND e.attribution=dispatch.attribution AND (c.posting_id IS NULL OR p.event_id<>e.id
          OR c.sequence<>e.latest_sequence OR p.sequence<>c.sequence
          OR p.fingerprint<>c.statement_fingerprint OR p.target_amount<>c.target_amount
          OR e.net_amount<>c.target_amount))
    OR EXISTS(SELECT 1 FROM sbam.financial_resolution_effects c
      JOIN sbam.expense_events e ON e.id=c.economic_event_id
      WHERE c.resolution_id=p_id AND (e.financial_account_id<>budget.financial_account_id
        OR e.currency<>budget.currency OR e.attribution<>dispatch.attribution))
    OR coalesce((SELECT sum(target_amount) FROM sbam.financial_resolution_effects
      WHERE resolution_id=p_id),0)<>receipt.actual_total THEN
    RAISE EXCEPTION 'complete original economic effects and latest targets required'; END IF;
  SELECT jsonb_build_array('bam.terminal-financial-request/v1',receipt.dispatch_fingerprint,
    hold.admission_sha256,receipt.expected_reservation_state,
    receipt.expected_reservation_revision::text,receipt.claim_id::text,
    receipt.reconciliation_sha256,receipt.census_sha256,coalesce(jsonb_agg(
      jsonb_build_array(c.posting_id::text,c.statement_fingerprint,c.sequence-1)
      ORDER BY c.posting_id::text,c.statement_fingerprint,c.sequence), '[]'::jsonb))::text
    INTO payload FROM sbam.financial_resolution_effects c WHERE c.resolution_id=p_id;
  digest='sha256:'||encode(sha256(convert_to(replace(payload,' ',''),'UTF8')),'hex');
  IF digest<>receipt.request_fingerprint THEN
    RAISE EXCEPTION 'terminal verifier challenge fingerprint mismatch'; END IF;
  -- key_version is free text: use its JSON string directly without stripping its whitespace.
  payload='['||to_json(digest)::text||','||to_json(receipt.status)::text||','||
    to_json((receipt.actual_total*1000000000000)::numeric(38,0)::text)::text||','||
    to_json(receipt.evidence_sha256)::text||','||to_json(receipt.authority_id::text)::text||','||
    to_json(receipt.enrollment_generation::text)::text||','||to_json(receipt.key_version)::text||']';
  IF 'sha256:'||encode(sha256(convert_to(payload,'UTF8')),'hex')<>receipt.terminal_fingerprint THEN
    RAISE EXCEPTION 'terminal resolution fingerprint mismatch'; END IF;
  IF p_applied AND (NOT EXISTS(SELECT 1 FROM sbam.financial_budget_events e
      WHERE e.resolution_id=p_id AND e.kind='RESOLVE' AND e.reservation_id=hold.id
        AND e.reservation_revision=hold.revision AND e.operation_id=receipt.operation_id
        AND e.fingerprint=receipt.terminal_fingerprint
        AND e.revision=receipt.expected_budget_revision+1)
    OR NOT EXISTS(SELECT 1 FROM sbam.financial_resolution_outbox o
      WHERE o.resolution_id=p_id AND o.kind='FINANCIAL_RESOLVED')
    OR NOT EXISTS(SELECT 1 FROM sbam.audit_log a WHERE a.id=p_id AND a.tenant_id IS NULL
      AND a.entity_type='financial_terminal_resolutions' AND a.entity_id=p_id::text
      AND a.action='FINANCIAL_RESOLVED')) THEN
    RAISE EXCEPTION 'terminal resolution/event/audit/outbox must commit together'; END IF;
  now_at=clock_timestamp();
  IF now_at<first_at OR now_at>=least(enrollment.valid_until,receipt.valid_until) THEN
    RAISE EXCEPTION 'terminal eligibility expired/regressed after checks'; END IF;
END $$"""

DEFERRED = r"""CREATE FUNCTION bam_finance.check_terminal_commit() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE rid uuid; cid uuid;
BEGIN
  IF TG_TABLE_NAME='financial_resolution_conflicts' THEN cid=NEW.id;
  ELSIF TG_TABLE_NAME='financial_resolution_outbox' THEN
    rid=NEW.resolution_id; cid=NEW.conflict_id;
  ELSIF TG_TABLE_NAME='financial_terminal_resolutions' THEN rid=NEW.id;
  ELSE rid=NEW.resolution_id; END IF;
  IF rid IS NOT NULL THEN PERFORM bam_finance.validate_resolution_v1(rid,true); END IF;
  IF cid IS NOT NULL AND NOT EXISTS(SELECT 1 FROM sbam.financial_resolution_outbox
    WHERE conflict_id=cid AND kind='FINANCIAL_RESOLUTION_QUARANTINED') THEN
    RAISE EXCEPTION 'terminal quarantine requires atomic outbox'; END IF;
  RETURN NULL;
END $$"""

APPLY = r"""CREATE FUNCTION bam_finance.apply_terminal_v1(p_id uuid) RETURNS uuid
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE receipt sbam.financial_terminal_resolutions%ROWTYPE;
  hold sbam.financial_reservations%ROWTYPE; budget sbam.financial_budgets%ROWTYPE;
  eid uuid; now_at timestamptz;
BEGIN
  -- INVOKER/zero runtime grants in the disabled prototype. Production owner/outer EXECUTE
  -- requires separate reviewed deployment; no generic tenant/worker may call this entry.
  SELECT id INTO eid FROM sbam.financial_budget_events WHERE resolution_id=p_id;
  IF FOUND THEN RETURN eid; END IF; -- exact immutable fact replay, never a send capability
  PERFORM bam_finance.validate_resolution_v1(p_id,false);
  SELECT * INTO receipt FROM sbam.financial_terminal_resolutions WHERE id=p_id;
  SELECT * INTO hold FROM sbam.financial_reservations WHERE id=receipt.reservation_id FOR UPDATE;
  SELECT * INTO budget FROM sbam.financial_budgets WHERE id=receipt.budget_id FOR UPDATE;
  now_at=clock_timestamp();
  IF now_at>=receipt.valid_until OR budget.held<hold.amount THEN
    RAISE EXCEPTION 'fresh complete covered terminal exposure required'; END IF;
  UPDATE sbam.financial_reservations SET state='RESOLVED',revision=revision+1,
    changed_at=now_at WHERE id=hold.id AND revision=receipt.expected_reservation_revision;
  IF NOT FOUND THEN RAISE EXCEPTION 'terminal hold compare-and-set refused'; END IF;
  UPDATE sbam.financial_budgets SET held=held-hold.amount,revision=revision+1
    WHERE id=budget.id AND revision=receipt.expected_budget_revision;
  IF NOT FOUND THEN RAISE EXCEPTION 'terminal budget compare-and-set refused'; END IF;
  eid=p_id;
  INSERT INTO sbam.financial_budget_events(id,budget_id,operation_id,fingerprint,kind,revision,
    reservation_id,reservation_revision,resolution_id,next_state,held_delta,expense_delta,
    held_after,expense_after,recorded_at) VALUES(eid,budget.id,receipt.operation_id,
    receipt.terminal_fingerprint,'RESOLVE',budget.revision+1,hold.id,hold.revision+1,p_id,
    'RESOLVED',-hold.amount,0,budget.held-hold.amount,budget.net_expense,now_at);
  INSERT INTO sbam.financial_resolution_outbox(id,resolution_id,kind,recorded_at)
    VALUES(p_id,p_id,'FINANCIAL_RESOLVED',now_at);
  INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,correlation_id,
    idempotency_key,at) VALUES(p_id,NULL,'SYSTEM','FINANCIAL_RESOLVED',
    'financial_terminal_resolutions',p_id::text,p_id::text,p_id::text,now_at);
  IF clock_timestamp()>=receipt.valid_until THEN
    RAISE EXCEPTION 'terminal proof expired after final writes; rollback required'; END IF;
  RETURN eid;
END $$"""

FUNCTIONS = (GUARD, VALIDATE, DEFERRED, APPLY)
