# Recovery manifest preflight (D12 partial)

`sbam_api.recovery.manifest` implements immutable inventory, canonical metadata fingerprints,
dependency ordering and reconciliation-gap detection. It has no store connection, secret
reader, restore command, deletion action, external-ledger provider or activation endpoint.
No empty result from this module permits starting services or sending external work.

A platform manifest requires business PostgreSQL, identity, Temporal, objects, knowledge
and Vault domains. The exact configured store list must match the captured list: Temporal
execution/visibility and any separate vendor databases need separate entries even though
they share a domain. Optional observability stores are inventoried explicitly. The source
inventory must come from reviewed runtime configuration; providing a fabricated list can
still produce structurally valid metadata. No runtime inventory discovery is claimed.

Each entry binds immutable source instance/generation, engine version, capture method,
checkpoint receipt digest, content/holds/version inventory digest, restore dependencies
and nonsecret required key versions. A common boundary receipt binds the cross-store drain
or reconciliation plan, not a fictional cross-database transaction or universal LSN. A
supported embedded backup API or closure of every API/worker/maintenance handle is required
for knowledge captures. Inventory must cover WAL/SHM/metadata closure; a live tar is not an
accepted method. Object captures require versions, supported snapshot API or stopped handles.

Metadata is hashed with the existing shared canonical implementation, domain-separated as
`bam.recovery-manifest/v1`. Order-only inventory changes do not alter its digest; source,
release, schema, dependency, key or checkpoint changes do. External 64-bit sequences and
generations are serialized as decimal strings to preserve exact identity. There is no
new Pydantic/wire contract. Typed constructors are internal values for a future authenticated
inventory adapter. A digest is integrity metadata, not an authenticity/signature receipt.

All receipt references are SHA-256 digests. Version IDs and names are bounded nonsecret
inventory identifiers. Never place keys, passwords, tokens, signed URLs or credential-bearing
paths here; syntactic validation cannot identify every secret encoded as an identifier.
Actual evidence bytes belong in independently retained protected custody. Application DB
ciphertext keys, infrastructure/Vault custody, OTP delivery, session signing, IdP signing
and backup encryption are distinct domains. Same version text in two domains does not make
the keys interchangeable. Key inventory authenticity and decryption compatibility remain
external proof requirements; an available OTP key does not revoke or validate a JWT.

The captured high-water binds an external ledger identity, recovery epoch, revocation
sequence and deletion sequence. Current values must come from that ledger outside restored
SQL. Wrong ledger or any regressed coordinate refuses metadata compatibility. A newer revoke
or deletion high-water requires replay/reconciliation; an unchanged recovery epoch requires
advancement. No high-water proves current grants. No method advances a ledger or releases
an epoch. Fencing, grant authorization and session revocation are separate authorities.

Before any future release, a protected executor must independently establish outbound-disabled
isolation; actual store counts/constraints/byte and key compatibility; held/deleted lineage;
IdP/session invalidation; Temporal and embedded generations; immutable economic identities;
outbox/inbox crash replay and uncertain reservations; externally retained high-water replay;
all old publishers fenced and acknowledged drain; and owner approval. A dispatch claimed
before revocation may already have emitted an RPC. Missing acknowledgement remains uncertain,
never proof that every sender stopped. Restore must not silently refund unknown exposure or
resend old mail. Rollback must preserve new post-cutover facts. Purge scope remains empty.

Qualification is offline synthetic metadata only. Dependency cycle/dangling checks, exact
vendor-store completeness, missing key domains/versions, timezone/digest identity and
revocation/deletion regressions are tested. No backup capture, custodian selection, isolated
restore, hosted recovery time/point or production activation acceptance is implied.
