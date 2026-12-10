# Storage source catalogue and handling boundaries

`sbam_api.storage.source_catalog` inventories relational storage references without reading
SQL rows, JSON bodies or object bytes. It adds no route, grants, schema, collector or
automatic sharing. Its candidates are inventory inputs, never download authorization.

The catalogue was checked against the model discovery on integration base eb7cc4fd:
17 direct/list slots across ten tables. `coverage_issues` checks every declared locator
and classifies discovered `sbam` JSON columns and names ending `_key`, `_keys` or `_path`.
This is a bounded metadata census, not proof that arbitrary text/URIs, Temporal payloads,
Cognee stores, caches or vendor databases contain no other references. New columns fail
coverage; new nested JSON shapes still require contract review even without column drift.

| Source | Object slots | Content-byte hash available |
|---|---|---|
| artifacts | storage_key | sha256 |
| document_versions | storage_key, derived_md_key, derived_json_key | raw storage_key only |
| master_documents | storage_key, derived_md_key, derived_json_key | raw storage_key only |
| code_attempts | bundle_key | none certified here |
| knowledge_versions | okf_bundle_key | okf_sha256 |
| sow_exports | storage_key | sha256 |
| workflow_schemas | storage_key | sha256 |
| sandbox_runs | egress_log_key, outputs_key, logs_key | none certified here |
| test_runs | report_key | none certified here |
| test_datasets | files_keys, mocks_keys | none per member certified here |

Parent links and scan/publication field names describe the resolver requirements. They
do not certify foreign keys, content integrity, terminal state or successful antivirus
inspection. Raw document hashes do not describe derived Markdown/JSON. Code file-map,
dataset aggregate, test-suite and runtime digests do not describe archive/report bytes.

`candidate_keys` requires exact typed tenant/project identity, bounded complete key lists,
valid storage-key syntax and matching byte hashes where declared. Tenant master rows
with NULL project use the existing zero-project key sentinel; it is not a real Project.
Missing projection fields fail rather than reporting an empty inventory. Optional NULL
slots produce no candidate. Quarantine keys remain inventory candidates. The optional
third UUID in a storage key is not universally a workflow: scan paths use a scan ID and
schema uploads may reuse a source key. A typed resolver must validate its actual meaning.

All JSON carriers remain opaque to extraction. Known semantic pointers are explicitly
registered: master snapshot documents' derived_md_key; audit after.tar_key for workflow
UI/server builds; masters scan accepted pending_key and completed report_key. Existing
contract types and source scope must be resolved under current authority before fetching.
An audit entity_id is a polymorphic string, not a scoped FK. Server build base_layer_key
and top_layer_key are cache hashes, not object keys. A snapshot's raw sha256 must not be
compared with its derived Markdown key, and its project cannot replace the original
tenant-master source scope. Arbitrary JSON key names and user text never create links.

Assistant messages currently have a text contract, not an attachment contract. Their
thread has explicit user_id ownership. No generic created_by/audit actor field is treated
as private ownership, and no object key/hash implies sharing. `required_handling` computes
only the most restrictive provenance label: private input keeps a derived result private;
different owners, projects, tenants or unknown labels refuse implicit aggregation. It
does not authorize any actor or recipient. Existing rows need explicit reviewed labels
and authenticated, current source access; this module does not backfill them.

Before integration enables object access, each source resolver must join current actor,
tenant/project/private authority with exact source revision, publication/scan state and
artifact generation; verify bytes; and fence late publication/recovery. SQL, object,
knowledge and derived-data retention/holds/deletion must close the same lineage. No
object gateway or recovery acceptance is claimed by these pure catalogue checks.
