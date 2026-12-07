# Pinned Compose activation planning

The internal `compose_planner.plan_compose` operation connects the bounded command
runner with the release/consumer policy. It performs only two `docker compose config`
calls. There is no enabled CLI, daemon mutation, pull/build, service start or readiness.

The caller must hold the activation lock and establish root-controlled immutable release
contents, release receipt/image pins, approved profiles/inventories, descriptor-validated
generation settings and a protected scratch parent. This API does not establish those
trust properties. Untrusted Compose includes/extends/plugins or settings are not safe
input. The local Docker executable/system Compose plugin also require trusted provenance.

The caller must also supply the independently approved complete selected-service to
image-digest inventory from protected release receipts/dependency approval. Never derive
this inventory from either resolved model. Both baseline and final service sets and
images must exactly match it; tags, missing/extra services and a hard-coded different
digest refuse planning. `ReleasePlan.images` supplies build image environment pins but
does not cover all third-party services or prove their service-to-image bindings. The
full approval inventory is a separate mandatory input, whose provenance remains a
controller preflight obligation. No fallback trusts whatever Compose resolves.

Both resolutions use the exact release file order, profiles, project and pinned
generation `.compose.env`. Explicit environment image pins take precedence over settings;
the secret directory is the same immutable generation, never `current`. Docker host is
the local Unix socket; a private empty Docker-config directory avoids user contexts.

The intermediate reader overlay changes restart to `no`, adds the reader group only to
readers, drops capabilities and adds no-new-privileges, and sets total memory/swap to the
baseline's final selected profile memory budget. It does not invent budgets or alter
declared mounts/images. Secret definitions reference only individual generation files.
The final model must pass the merged consumer policy. Missing/ambiguous budgets fail.

Temporary metadata files contain paths/protection fields, not secret values, and are
removed before returning. The returned overlay is private caller data and hidden from
repr; preserve it with a verified immutable activation identity before recreation.
Resolved configuration can contain sensitive settings and is never logged or returned.
Command uncertainty propagates as structured status; it must not be converted to READY.

No actual Docker call, protected-file provenance, model-merge compatibility, runtime
isolation/file-access, health, cold boot or rotation proof follows from synthetic tests.
The concrete controller still needs bounded owned recreation/reconciliation, whole
inventory verification and readiness publication under the same activation lock.
