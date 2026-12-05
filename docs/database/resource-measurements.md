# Resource-counter facts (D11 partial)

This is deterministic interpretation of supplied counter samples. It reads no host, database,
credential, process or network and enables no collector, route, pricing, billing or ledger.
Existing PhysicalEventKey, Attribution, Measurement and Observation are reused unchanged.

ResourceInstanceRef requires cell/deployment and counter-host identity/boot metadata plus a
full container ID, canonical host ID, kernel cgroup integer with lifecycle generation, or
enrolled VM UUID with VM generation. These are format checks, not collector authentication.
A VM may move hosts: VM identity is its enrolled UUID/generation; outer host placement stays
in evidence. Host/container/cgroup identities include the relevant host incarnation.
Counter-owning domain changes require a real reset epoch; never mix guest/hypervisor series.

A stable enrolled producer + physical resource + source counter name + reset epochs/sample
sequences identifies the fact. Tenant/project/user/run attribution is outside that key.
Cell/deployment labels, VM host movement and interpretation/meter/unit versions cannot mint
a second fact. Changed metadata or interpretation conflicts under the same key instead of
posting twice. Actual resource/boot/VM/cgroup incarnation or counter reset is distinct.

Collectors must authenticate/enrol the actual source and retain one authoritative sampler
and persisted sequence/reset lineage. Handover/retry/restore reuses original records; it
must not mint producer/reset IDs for a process restart. Multiple collectors cannot turn
one counter into independently billable streams. This module supplies none of those leases,
source verifiers or immutable dispatch/attribution adapters. Existing private ingestion
still owns producer/attribution checks and transactional replay/quarantine arbitration.

Only adjacent, ordered samples in the same reset epoch and explicit clock/gap limits yield
a delta. Missing endpoint/time, sequence gaps, resets, counter decrease, source clock
regression/skew or incomplete quality yields quantity=None/UNKNOWN, never zero. A genuine
unchanged counter yields known zero; estimated inputs remain ESTIMATED. Decimal subtraction
uses exact integer scaling, independent of the caller's Decimal precision. Monotonic clocks
and large sequence IDs enter canonical evidence as strings, avoiding unsafe JSON integers.
Late historical delivery alone does not alter fact identity or fabricate a new clock.

The immutable canonical evidence bytes bind original samples, placement, units, continuity
and policy version to the observation hash. A computed hash proves neither custody nor
physical truth; persist/verify evidence under the selected source and recovery contracts
before acknowledgement or financial use. No estimated/unknown resource fact is an actual
expense, customer charge or entitlement. Those authorities remain separate.

Inclusive host/VM/container/cgroup counters must not be summed by default. Rollup requires
an exclusive allocation cut, versioned policy and residual/shared overhead accounting.
Storage logical retained bytes, physical repository bytes and transferred bytes are separate
meters; dedup savings never establish customer-specific marginal cost, backup independence
or erasure. Gauges/byte-seconds and VM lifecycle integration are not implemented here.

Qualification:45new cases +128existing metering/source/pricing/expense unit/SQLite cases =
173PASS1.75s, strict static2files and secret scan. No new table/migration, authenticated
collector, actual-role PostgreSQL, aggregate allocation, quota/reserve, lifecycle event
publisher, custody/restore or full-make-check acceptance is claimed by this partial slice.
