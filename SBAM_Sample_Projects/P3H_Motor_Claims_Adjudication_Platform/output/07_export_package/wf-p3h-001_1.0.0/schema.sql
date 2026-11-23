-- Workflow schema.sql (TD §12.6): every table in every Sub-Skill's v_variables.tables.
-- Workflow wf-p3h-001 · Aurelia Mutual Insurance

CREATE OR REPLACE FUNCTION sbam_reject_handoff_change() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'state handoff tables are append-only';
END;
$$ LANGUAGE plpgsql;

CREATE TABLE IF NOT EXISTS policies (
    policy_number TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    premium_status TEXT NOT NULL,
    covered_perils TEXT NOT NULL,
    compulsory_excess NUMERIC(10, 2) NOT NULL,
    voluntary_excess NUMERIC(10, 2) NOT NULL DEFAULT 0,
    vehicle_limit NUMERIC(12, 2) NOT NULL,
    inception_date DATE NOT NULL
);

CREATE TABLE IF NOT EXISTS claims (
    claim_id TEXT PRIMARY KEY,
    policy_number TEXT NOT NULL REFERENCES policies (policy_number),
    claimant_id TEXT NOT NULL,
    vehicle_registration TEXT NOT NULL,
    loss_date DATE NOT NULL,
    loss_type TEXT NOT NULL,
    region TEXT NOT NULL,
    repairer_id TEXT,
    handler_id TEXT,
    adjuster_id TEXT,
    payee_id TEXT,
    status TEXT NOT NULL DEFAULT 'NEW',
    coverage_status TEXT,
    fraud_score INTEGER,
    estimate_status TEXT,
    payout_amount NUMERIC(12, 2)
);

CREATE TABLE IF NOT EXISTS claim_fields (
    claim_id TEXT NOT NULL REFERENCES claims (claim_id),
    field_name TEXT NOT NULL,
    value TEXT,
    PRIMARY KEY (claim_id, field_name)
);

CREATE TABLE IF NOT EXISTS fnol_required_fields (
    field_name TEXT PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS fraud_rules (
    rule_id TEXT PRIMARY KEY,
    description TEXT NOT NULL,
    weight INTEGER NOT NULL CHECK (weight BETWEEN 0 AND 100),
    active BOOLEAN NOT NULL DEFAULT true
);

CREATE TABLE IF NOT EXISTS fraud_rule_hits (
    claim_id TEXT NOT NULL REFERENCES claims (claim_id),
    rule_id TEXT NOT NULL REFERENCES fraud_rules (rule_id),
    PRIMARY KEY (claim_id, rule_id)
);

CREATE TABLE IF NOT EXISTS fraud_rule_runs (
    claim_id TEXT NOT NULL REFERENCES claims (claim_id),
    rule_id TEXT NOT NULL REFERENCES fraud_rules (rule_id),
    ran_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (claim_id, rule_id)
);

CREATE TABLE IF NOT EXISTS vehicles (
    registration TEXT PRIMARY KEY,
    make_model TEXT NOT NULL,
    year INTEGER NOT NULL,
    market_value NUMERIC(12, 2)
);

CREATE TABLE IF NOT EXISTS repairer_rates (
    repairer_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    labour_rate NUMERIC(8, 2) NOT NULL
);

CREATE TABLE IF NOT EXISTS handlers (
    handler_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    authority_limit NUMERIC(12, 2) NOT NULL
);

CREATE TABLE IF NOT EXISTS adjusters (
    adjuster_id TEXT PRIMARY KEY,
    region TEXT NOT NULL,
    skills TEXT NOT NULL,
    open_cases INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS payees (
    payee_id TEXT PRIMARY KEY,
    payee_type TEXT NOT NULL,
    account_ref TEXT NOT NULL,
    verified BOOLEAN NOT NULL DEFAULT false
);

CREATE TABLE IF NOT EXISTS payment_instructions (
    instruction_ref TEXT PRIMARY KEY,
    claim_id TEXT NOT NULL REFERENCES claims (claim_id),
    amount NUMERIC(12, 2) NOT NULL,
    issued_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS claimants (
    claimant_id TEXT PRIMARY KEY,
    preferred_channel TEXT NOT NULL CHECK (preferred_channel IN ('EMAIL', 'SMS', 'POST')),
    contact_consent BOOLEAN NOT NULL DEFAULT false
);

CREATE TABLE IF NOT EXISTS message_templates (
    template_id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    body TEXT NOT NULL,
    approved BOOLEAN NOT NULL DEFAULT false
);

-- append-only state handoff for MS01.1_FNOL_Intake_Validator
CREATE TABLE IF NOT EXISTS fnol_intake_handoff (
    id BIGSERIAL PRIMARY KEY,
    skill_id TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TRIGGER fnol_intake_handoff_append_only BEFORE UPDATE OR DELETE ON fnol_intake_handoff
    FOR EACH ROW EXECUTE FUNCTION sbam_reject_handoff_change();

-- append-only state handoff for MS01.2_Policy_Coverage_Verifier
CREATE TABLE IF NOT EXISTS coverage_check_handoff (
    id BIGSERIAL PRIMARY KEY,
    skill_id TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TRIGGER coverage_check_handoff_append_only BEFORE UPDATE OR DELETE ON coverage_check_handoff
    FOR EACH ROW EXECUTE FUNCTION sbam_reject_handoff_change();

-- append-only state handoff for MS02.1_Fraud_Rule_Scorer
CREATE TABLE IF NOT EXISTS fraud_score_handoff (
    id BIGSERIAL PRIMARY KEY,
    skill_id TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TRIGGER fraud_score_handoff_append_only BEFORE UPDATE OR DELETE ON fraud_score_handoff
    FOR EACH ROW EXECUTE FUNCTION sbam_reject_handoff_change();

-- append-only state handoff for MS02.2_Duplicate_Claim_Detector
CREATE TABLE IF NOT EXISTS duplicate_claim_handoff (
    id BIGSERIAL PRIMARY KEY,
    skill_id TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TRIGGER duplicate_claim_handoff_append_only BEFORE UPDATE OR DELETE ON duplicate_claim_handoff
    FOR EACH ROW EXECUTE FUNCTION sbam_reject_handoff_change();

-- append-only state handoff for MS03.1_Damage_Estimate_Validator
CREATE TABLE IF NOT EXISTS estimate_check_handoff (
    id BIGSERIAL PRIMARY KEY,
    skill_id TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TRIGGER estimate_check_handoff_append_only BEFORE UPDATE OR DELETE ON estimate_check_handoff
    FOR EACH ROW EXECUTE FUNCTION sbam_reject_handoff_change();

-- append-only state handoff for MS03.2_Payout_Calculator
CREATE TABLE IF NOT EXISTS payout_calc_handoff (
    id BIGSERIAL PRIMARY KEY,
    skill_id TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TRIGGER payout_calc_handoff_append_only BEFORE UPDATE OR DELETE ON payout_calc_handoff
    FOR EACH ROW EXECUTE FUNCTION sbam_reject_handoff_change();

-- append-only state handoff for MS03.3_Adjuster_Assignment_Router
CREATE TABLE IF NOT EXISTS adjuster_assignment_handoff (
    id BIGSERIAL PRIMARY KEY,
    skill_id TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TRIGGER adjuster_assignment_handoff_append_only BEFORE UPDATE OR DELETE ON adjuster_assignment_handoff
    FOR EACH ROW EXECUTE FUNCTION sbam_reject_handoff_change();

-- append-only state handoff for MS04.1_Settlement_Payment_Instructor
CREATE TABLE IF NOT EXISTS payment_instruction_handoff (
    id BIGSERIAL PRIMARY KEY,
    skill_id TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TRIGGER payment_instruction_handoff_append_only BEFORE UPDATE OR DELETE ON payment_instruction_handoff
    FOR EACH ROW EXECUTE FUNCTION sbam_reject_handoff_change();

-- append-only state handoff for MS04.2_Claimant_Notification_Dispatcher
CREATE TABLE IF NOT EXISTS claimant_notification_handoff (
    id BIGSERIAL PRIMARY KEY,
    skill_id TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TRIGGER claimant_notification_handoff_append_only BEFORE UPDATE OR DELETE ON claimant_notification_handoff
    FOR EACH ROW EXECUTE FUNCTION sbam_reject_handoff_change();
