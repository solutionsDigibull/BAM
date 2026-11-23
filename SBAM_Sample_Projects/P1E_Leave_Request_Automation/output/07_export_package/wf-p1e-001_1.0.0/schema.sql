-- Workflow schema.sql (TD §12.6): every table in every Sub-Skill's v_variables.tables.
-- Workflow wf-p1e-001 · Brightleaf Dental Group

CREATE OR REPLACE FUNCTION sbam_reject_handoff_change() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'state handoff tables are append-only';
END;
$$ LANGUAGE plpgsql;

CREATE TABLE IF NOT EXISTS leave_requests (
    request_id TEXT PRIMARY KEY,
    employee_id TEXT NOT NULL,
    leave_type TEXT NOT NULL CHECK (leave_type IN ('ANNUAL', 'SICK', 'UNPAID')),
    start_date DATE NOT NULL,
    end_date DATE NOT NULL,
    status TEXT NOT NULL DEFAULT 'SUBMITTED',
    notified_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS leave_balances (
    employee_id TEXT PRIMARY KEY,
    available_days INTEGER NOT NULL CHECK (available_days >= 0),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS blackout_periods (
    period_id SERIAL PRIMARY KEY,
    clinic TEXT NOT NULL,
    start_date DATE NOT NULL,
    end_date DATE NOT NULL,
    reason TEXT NOT NULL
);

-- append-only state handoff for MS01.1_Leave_Request_Validator
CREATE TABLE IF NOT EXISTS leave_validation_handoff (
    id BIGSERIAL PRIMARY KEY,
    skill_id TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TRIGGER leave_validation_handoff_append_only BEFORE UPDATE OR DELETE ON leave_validation_handoff
    FOR EACH ROW EXECUTE FUNCTION sbam_reject_handoff_change();

-- append-only state handoff for MS01.2_Leave_Approval_Notifier
CREATE TABLE IF NOT EXISTS leave_notification_handoff (
    id BIGSERIAL PRIMARY KEY,
    skill_id TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TRIGGER leave_notification_handoff_append_only BEFORE UPDATE OR DELETE ON leave_notification_handoff
    FOR EACH ROW EXECUTE FUNCTION sbam_reject_handoff_change();
