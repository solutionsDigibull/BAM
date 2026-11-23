-- Aurelia Claims Core: reference schema extract (read replica). Supplied by Aurelia IT.
-- SBAM uses this as the base schema for the workflow (TD 12.6, rule 1).
CREATE TABLE policies (
    policy_number TEXT PRIMARY KEY,
    status TEXT NOT NULL,              -- IN_FORCE | LAPSED | CANCELLED
    premium_status TEXT NOT NULL,      -- PAID | ARREARS
    covered_perils TEXT NOT NULL,      -- comma separated
    compulsory_excess NUMERIC(10, 2) NOT NULL,
    voluntary_excess NUMERIC(10, 2) NOT NULL DEFAULT 0,
    vehicle_limit NUMERIC(12, 2) NOT NULL,
    inception_date DATE NOT NULL
);

CREATE TABLE claims (
    claim_id TEXT PRIMARY KEY,
    policy_number TEXT NOT NULL REFERENCES policies (policy_number),
    claimant_id TEXT NOT NULL,
    vehicle_registration TEXT NOT NULL,
    loss_date DATE NOT NULL,
    loss_type TEXT NOT NULL,
    region TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'NEW'
);

CREATE TABLE vehicles (
    registration TEXT PRIMARY KEY,
    make_model TEXT NOT NULL,
    year INTEGER NOT NULL,
    market_value NUMERIC(12, 2)
);
