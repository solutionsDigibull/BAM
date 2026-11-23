-- Workflow schema.sql (TD §12.6): every table in every Sub-Skill's v_variables.tables.
-- Workflow wf-p2m-001 · Meridian Freight Ltd

CREATE OR REPLACE FUNCTION sbam_reject_handoff_change() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'state handoff tables are append-only';
END;
$$ LANGUAGE plpgsql;

CREATE TABLE IF NOT EXISTS invoices (
    invoice_id TEXT PRIMARY KEY,
    vendor_id TEXT,
    vendor_tax_id TEXT NOT NULL,
    invoice_number TEXT NOT NULL,
    po_number TEXT,
    cost_center TEXT,
    currency CHAR(3) NOT NULL,
    total NUMERIC(14, 2) NOT NULL,
    status TEXT NOT NULL DEFAULT 'CAPTURED'
);

CREATE TABLE IF NOT EXISTS invoice_lines (
    line_id SERIAL PRIMARY KEY,
    invoice_id TEXT NOT NULL REFERENCES invoices (invoice_id),
    description TEXT NOT NULL,
    quantity NUMERIC(12, 3) NOT NULL,
    unit_price NUMERIC(14, 4) NOT NULL
);

CREATE TABLE IF NOT EXISTS vendors (
    vendor_id TEXT PRIMARY KEY,
    tax_id TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    status TEXT NOT NULL,
    bank_verified_on DATE
);

CREATE TABLE IF NOT EXISTS purchase_orders (
    po_number TEXT PRIMARY KEY,
    vendor_id TEXT NOT NULL,
    requester_id TEXT NOT NULL,
    total NUMERIC(14, 2) NOT NULL
);

CREATE TABLE IF NOT EXISTS goods_receipts (
    receipt_id TEXT PRIMARY KEY,
    po_number TEXT NOT NULL REFERENCES purchase_orders (po_number),
    amount NUMERIC(14, 2) NOT NULL,
    received_on DATE NOT NULL
);

CREATE TABLE IF NOT EXISTS approvers (
    user_id TEXT NOT NULL,
    cost_center TEXT NOT NULL,
    role TEXT NOT NULL,
    limit_gbp NUMERIC(14, 2) NOT NULL,
    PRIMARY KEY (user_id, cost_center)
);

-- append-only state handoff for MS01.1_Invoice_Field_Validator
CREATE TABLE IF NOT EXISTS invoice_intake_handoff (
    id BIGSERIAL PRIMARY KEY,
    skill_id TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TRIGGER invoice_intake_handoff_append_only BEFORE UPDATE OR DELETE ON invoice_intake_handoff
    FOR EACH ROW EXECUTE FUNCTION sbam_reject_handoff_change();

-- append-only state handoff for MS01.2_Duplicate_Invoice_Detector
CREATE TABLE IF NOT EXISTS duplicate_check_handoff (
    id BIGSERIAL PRIMARY KEY,
    skill_id TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TRIGGER duplicate_check_handoff_append_only BEFORE UPDATE OR DELETE ON duplicate_check_handoff
    FOR EACH ROW EXECUTE FUNCTION sbam_reject_handoff_change();

-- append-only state handoff for MS01.3_Vendor_Master_Matcher
CREATE TABLE IF NOT EXISTS vendor_match_handoff (
    id BIGSERIAL PRIMARY KEY,
    skill_id TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TRIGGER vendor_match_handoff_append_only BEFORE UPDATE OR DELETE ON vendor_match_handoff
    FOR EACH ROW EXECUTE FUNCTION sbam_reject_handoff_change();

-- append-only state handoff for MS02.1_Three_Way_Match_Validator
CREATE TABLE IF NOT EXISTS three_way_match_handoff (
    id BIGSERIAL PRIMARY KEY,
    skill_id TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TRIGGER three_way_match_handoff_append_only BEFORE UPDATE OR DELETE ON three_way_match_handoff
    FOR EACH ROW EXECUTE FUNCTION sbam_reject_handoff_change();

-- append-only state handoff for MS02.2_Approval_Router
CREATE TABLE IF NOT EXISTS approval_routing_handoff (
    id BIGSERIAL PRIMARY KEY,
    skill_id TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TRIGGER approval_routing_handoff_append_only BEFORE UPDATE OR DELETE ON approval_routing_handoff
    FOR EACH ROW EXECUTE FUNCTION sbam_reject_handoff_change();
