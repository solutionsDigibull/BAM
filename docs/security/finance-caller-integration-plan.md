# Finance writers: what "first production caller" requires (builder 10e850, 2026-12-13) — PLAN, nothing built

Owner direction: do not leave the 7 finance writers held merely for lack of callers; identify/implement the caller integration when dependencies permit.
Finding after reading the code: **dependencies do not permit an AMBER implementation yet**, and the missing pieces are all new authority (RED). Concretely:

1. **There is no concrete admission gateway.** `workers/llm/admission_adapter.py` defines `AdmissionGateway` (a `Protocol`: prepare / admit / claim / publish / uncertain) and `WorkerAdmissionAdapter`;
   `llm_admission/finance_ports.py` defines the DTOs (`DispatchRequest`, `BoundCertificate`, `TerminalRequest`, `FinanceVerifier`...). Nothing implements the Protocol or constructs the adapter outside tests.
   The LLM call path (`workers/llm/client.py::run` -> `budget.reserve` -> `store.reserve`) still uses the OLD `llm_budget_reservations` table, not `financial_reservations`.
2. **The 7 writers are the in-process domain algorithm**, not routines: `FinancialExposureRepository.reserve` re-derives price binding, caps and fingerprints in Python (`exposure.admit`) against a SQLAlchemy session. The contract (§3) requires `bam_finance.<op>_v1` SECURITY DEFINER routines
   with the budget row lock (R6), exact column grants and opaque errors; the Python repository cannot be the production authority on a COMMAND/JOB principal.
3. **No finance principal exists**: no `bam_finance` schema / owner role / runtime group / LOGIN, no EXECUTE grants, no routine registry entries; migrations 0094-0096 are frozen DDL with no runtime grants.

## Smallest slice that would make the first writer production-wired (all RED)
A. `bam_finance_owner` + schema `bam_finance` + a restricted finance LOGIN group (provisioning + registry drift coverage).
B. `bam_finance.reserve_v1(...)` porting `reserve`: opaque 28000 errors, budget row `FOR NO KEY UPDATE` (F4 overspend serialization), economic-key replay vs conflict (§5), audit + `financial_budget_events` receipt in one transaction. Same for `transition_v1`.
C. A concrete `AdmissionGateway` for the LLM worker that calls B on the finance principal (commit-first: claim commits, provider dispatch after, outside the lock), replacing `budget.reserve`.
D. Tests §6 (positive / over-cap / cross-tenant / wrong producer / concurrent reserves never exceed the cap / replay one charge / key reuse with changed fingerprint refused) on the routed PG gate.
Ledger `submit/_conflict` and metering `ingest/_quarantine` are the second/third wiring (consumer inbox `expense_source`, metering producers) and follow the same shape.

## What I will do without a reviewer
Nothing that grants or adds a routine. When a reviewer is available I will bring A+B as ONE package (DDL + grants + the 6 mandatory tests) rather than writer by writer. The old `llm_budget_reservations` writers
(`llm/repository.py::{reserve,release,claim,extend}`, `workers/llm/store.py`) stay held with the explicit reason "finance-adjacent; superseded by the gateway", not "no caller".
