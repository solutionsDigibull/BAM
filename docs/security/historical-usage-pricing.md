# Historical usage estimates

Status: **local implementation; not enabled in any route or worker**. This component
computes internal expenditure estimates. It does not post an expense, reserve budget,
price customer consumption, collect payment or replace provider reconciliation.

## Current source and boundary

The existing [LLM client](../../server/workers/sbam_workers/llm/client.py) converts
provider cost through `float`; `_cost` returns zero for absent/unrecognized values.
[Legacy LLM records](../../server/api/sbam_api/llm/models.py) store `Numeric(12,6)`.
Those paths remain unchanged. Their historical zero values must not be backfilled
as evidence that provider usage was free.

[Physical facts](../../server/api/sbam_api/metering/identity.py) and
[durable ingestion](metering-ingestion.md) distinguish missing usage, source identity,
attribution and conflicting delivery. Pricing consumes those immutable values; the
calculator cannot authenticate them. Ingestion acceptance alone is not permission
to incur an expense or create a customer charge.

## Exact selection and arithmetic

[Implementation](../../server/api/sbam_api/metering/pricing.py) uses internal frozen
values, with no new wire/Pydantic models or SQL migration:

- `PriceVersion`: nonzero version/account UUIDs, exact model, explicit uppercase
  three-letter currency code, nonempty half-open UTC validity interval, canonical
  source-document hash and 1–64 immutable rules. A code's shape does not establish
  that it is a supported settlement currency; the future catalog owner must do so.
- `PriceRule`: versioned meter, exact unit and nonnegative rate amount, exactly
  representable as `NUMERIC(28,12)`, for an explicit integer `units_per_rate` from
  1 to 10^18. A per-million-token amount uses 1,000,000 token units; a per-GiB
  amount uses 1,073,741,824 byte units. No rounded per-byte approximation is needed.
  Different time bases or tiers must be explicit versioned meters, not guessed.
  Rates/quantities outside these bounds refuse rather than round silently.
- `DispatchPriceBinding`: exact price UUID **and content fingerprint**, account,
  actual model and frozen pricing instant. The caller supplies this retained binding;
  the calculator has no current-price lookup or clock. The dispatch adapter must
  authenticate and persist the binding before provider dispatch. Failover, account
  changes or a different priced model require their own attempt/binding.
- `UsageEstimate`: source fact fingerprint, physical identity, dispatch binding,
  currency, exclusive quantities, unrounded line products, rounded total and policy.
  Quote fingerprints bind the exact source and selected price. They are references,
  not signatures, database immutability or financial authorization.

Only complete `REPORTED` or `ESTIMATED` `DELTA` measurements are eligible. Both still
produce an **estimate**. `UNKNOWN`, `INCOMPLETE`, missing quantities, gauge/cumulative
counters, unit mismatches, extra unpriced meters and absent meters refuse pricing.
No category defaults to zero; free categories require an explicit zero rate and
known quantity. Counter deltas and reset/gap handling belong in a verified collector.

Inclusive input/output totals can name separately priced subset meters. Each subset
must have its own same-unit leaf rule and one parent; duplicate, cyclic, nested or
multiply assigned subsets refuse. Subtract those quantities from the parent once,
then price the residual and each leaf. The price publisher must establish that
siblings represent **disjoint physical categories**; graph validation cannot prove
that the provider's counters are semantically disjoint. For example audio/video and
cache dimensions can overlap: do not publish them as disjoint siblings by guessing.
Negative residuals refuse. All observed meters require explicit rules, including
zero-priced categories; the calculator never silently discards a source category.

Quantities have exact `NUMERIC(28,9)` bounds. Integer fixed-point operands and rational arithmetic compute
products divided by each explicit rate denominator and sum them exactly, independent
of ambient Decimal context.
The versioned `bam.usage-estimate/half-even-12/v1` policy rounds the **whole sum once**
to scale 12, ties to even, and refuses `NUMERIC(28,12)` overflow. Exact line amounts
retain rational numerators/denominators; do not independently round or convert them
through float before ledger settlement. A future persistent representation must
retain those integers exactly (including sums with different denominators).
Any later tax, FX, discount, tier, minimum charge or invoice rounding requires its
own versioned policy, never reinterpretation of this one.

Synthetic example, not a provider price claim: 100 inclusive input tokens, 30 cached
reads, 20 inclusive output tokens and 5 reasoning tokens. Input at 0.000002, cache
read at 0.000001, output/reasoning at 0.000004 yields
`70×0.000002 + 30×0.000001 + 15×0.000004 + 5×0.000004 = 0.000250000000`.

## Provider evidence and economic deduplication

The [OpenRouter usage accounting reference](https://openrouter.ai/docs/cookbook/administration/usage-accounting)
distinguishes account charges from upstream inference cost. It also describes
multi-turn tool execution where visible token counts and total charges have different
coverage. Therefore estimates from final-turn tokens cannot prove the aggregate
provider bill. Wrapper responses, generation callbacks, parent totals, child turns
and invoices must reconcile to one reviewed economic-event identity per financial
account. Do not sum overlapping totals or treat a different delivery as a new expense.
BYOK can involve distinct account liabilities; the adapter must establish their
non-overlapping economic legs, not blindly add similarly named cost fields.

Provider-reported totals, credits and later corrections must remain independent
append-only evidence and postings. Unknown or uncertain spend stays unreconciled;
expiry alone cannot release a financial hold as if the provider charged nothing.
Customer consumption and future customer billing remain separate authorities.

The [Python Decimal reference](https://docs.python.org/3.12/library/decimal.html)
describes context-dependent arithmetic. This component uses integer fixed point, exact rational arithmetic and
exact Decimal construction to preserve results even under hostile precision/traps.
It accepts no float rates. Neither a source hash nor a quote hash verifies source
contents, reviewer approval, freshness or account ownership.

## Follow-up acceptance, including on the server

Run the focused contracts with existing workspace dependencies:

```sh
cd server
PYTHONPATH=api:contracts:workers python -m pytest tests/unit/test_metering_pricing.py -q
```

These checks establish calculation semantics, not PostgreSQL or production acceptance.
Full local `make check` is **NOT RUN**. Prior scratch-PG results for placement and
usage ingestion do not establish durable pricebooks or expense-ledger acceptance.

Before wiring this component, keep these executable tasks in the next adapter/schema
milestones:

1. Persist an owner-controlled immutable account/price catalog and dispatch bindings;
   unique version identity, exact document/hash correspondence, retention/holds,
   denied app-role mutations and no automatic live-price backfill. Restoring an old
   catalog must not create a new provider/account economic identity.
2. Verify actual Bifrost/OpenRouter fixtures for cached reads/writes, reasoning, mixed
   media, failover, BYOK, model revisions, provider discounts and multi-turn/tool
   parent/child coverage. Capture exact response shapes with synthetic accounts and
   reviewed redaction; never put prompts, credentials or customer payloads in logs.
3. Add durable account-scoped economic deduplication and append-only cost postings.
   Test concurrent callbacks, duplicate delivery, changed attribution, authoritative
   corrections, crash before/after commit, lost acknowledgement and restored replay.
   A revised estimate cannot overwrite or downgrade a settled provider expense.
4. Test global-account reservations versus tenant-local admissions as a durable saga;
   no cross-database atomicity claim or remote call under tenant SQL locks. Preserve
   uncertain holds through retries and recovery until evidence or explicit review.
5. Run actual restricted-role PostgreSQL, broker/tenant routes and isolated restoration
   on the selected server. Verify source bytes, retained price versions, external
   recovery/deletion high-water and consumer inboxes together. Then run serial full
   checks and required D1/D3/security review on the exact integrated local tip.

No catalog, ledger, quota, provider adapter, customer billing or runtime enforcement is
enabled by this calculation component. No live data was migrated, deleted or repriced.
