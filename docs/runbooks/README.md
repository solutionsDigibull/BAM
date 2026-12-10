# Runbooks

Operational procedures (issue E16.6 and earlier issues). The stuck Temporal workflow, OpenRouter outage, ClamAV failure and disk full runbooks below are written and not yet drilled; the UAT scripts and the readiness checklist are in [`docs/uat`](../uat/readiness-checklist.md).

- [Prerequisites: access and hosts](prerequisites.md) (E0.14): GHCR, OpenRouter key, KVM host, dev VM, Netbird, plus the team access checklist.
- [Deploy and roll back a release](deploy.md) (E16.4): `scripts/deploy.sh`, the release folders and log, the rollback drill.
- [Sandbox: the CubeSandbox host and the local runner](sandbox-host.md) (E13.2): configuring the test worker's sandbox, what the host must provide, why testing is blocked, the orphan reaper.
- [The certifying CubeSandbox run](cubesandbox-certifying-tests.md) (E13.6-T02, E14.1-T01): the one command a KVM host owner runs, what a pass looks like, how to record it in #127 and #129.
- [Backups and restore](backup-restore.md) (E16.5): nightly encrypted, append-only backups, the backup host, failed backups, the restore drill.
- [An API dependency bulkhead is saturated](bulkhead-saturated.md) (N-02b): the alert, what fails fast, how to tell which dependency, why readiness does not change.
- [The Workflow registry in Bifrost](workflow-registry.md) (WG-12): what is registered and when, supersede, lookup, reconcile, and what production needs (TLS, token, health check).
- [Keycloak: rotating the signing keys and the client secret](keycloak-key-rotation.md) (#795): adding an RSA key, making the old one passive, deleting it after 10 h; HMAC/AES keys; rollback.
- [Keycloak event alerts](keycloak-events.md) (#1038): failed sign-ins, a refused redirect URI, a configuration change; finding the tenant and actor in the audit log.
- [Postgres connection budget](postgres-connection-budget.md): `max_connections`, per-role limits, the worst-case arithmetic for the API, workers, Temporal, Keycloak and Langfuse, and `make pg-budget`.
- [Project connections: the keyring, rotation and loss](connections-secrets.md) (WG-16): the `sbam_secrets_keys` secret, the `*` active key, rotating with `rekey`, a compromised or lost key.
- [Keycloak admin service account `sbam-api-admin`](keycloak-admin-service-account.md) (#795): the roles it holds versus the calls SBAM makes, network containment, rotating its secret, watching its use.

Runbook structure: **Symptoms** · **Impact** · **Diagnosis** (commands, dashboards) · **Fix** · **Verification** · **Escalation**.
- [A Sub-Skill ended in BUILD_ERROR](builds-recovery.md) (WG-38): the registry preflight, the readiness line, recovering without a new project or a second paid run.

## Added by E16.6 (#145), written and not yet drilled

- [A Temporal workflow is stuck](temporal-stuck-workflow.md): alerts, finding the run and the queue's pollers, the CLI through `temporal-namespace`, restart, product recovery, signal, terminate.
- [LLM cost baseline](llm-cost-baseline.md): where the model spend goes (by prompt, model, build and phase), cache and fallback rates, before any cost optimisation.
- [OpenRouter or the model gateway is down](openrouter-outage.md): Bifrost and the alias fallbacks, telling an outage from a key, rate or configuration problem, what is not lost.
- [ClamAV is down or its signatures are stale](clamav-failure.md): the fail-safe scan (`SCAN_FAILED`), refreshing signatures, Retry of the documents.
- [The disk is full](disk-full.md): where data lives, safe ways to free space, the expansion step left open.
- UAT scripts: [Admin](../uat/admin-uat.md) and [FDE, including Commit and Staging](../uat/fde-uat.md). Readiness: [go-live checklist](../uat/readiness-checklist.md).
- Existing pages that cover the rest of the E16.6 list: sandbox host down ([sandbox-host.md](sandbox-host.md)), restore ([backup-restore.md](backup-restore.md), [restore-drill.md](restore-drill.md)), rollback ([deploy.md](deploy.md)), Staging and Commit ([staging-runtime.md](staging-runtime.md)).
