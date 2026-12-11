# 0057 — Portability and relocation of the shared infrastructure

- Status: Accepted
- Scope: for the testing server (tooling and rehearsals done; no live migration)
- Date: 2026-12-04
- Related: [0055](0055-shared-cubesandbox-host-and-gateway.md), [0056](0056-cubesandbox-testing-server-evaluation.md),
  [relocation runbook](../runbooks/shared-infra-relocation.md), `scripts/deploy.sh`, `scripts/backup.sh`, `scripts/restore-drill.sh` (E16)

**Requirement added by the owner:** the current implementation must be relocatable (multi-node, dedicated CubeSandbox hardware, cloud) without application source changes or rebuilt integrations.
Tier key: **T** testing server now, **S** staging, **P** production.

## Decision 1 — Reuse the E16 release system for the hosted stack; do not write another one (T/S/P)

**Found.** The hosted stack is the laptop development layout: `bam-stack.service` runs `compose.yaml` + `compose.override.yaml` from `/home/admin/BAM`; the override bind-mounts `../server` and runs `watchfiles` for the
workers and `uvicorn --reload` for the API (`compose/compose.override.yaml`, header: "Local development mode"). Consequence observed: editing a `.py` file restarts every hosted worker (`KeyboardInterrupt` in the logs of
`worker-llm`, `-build`, `-test`, `-certify` while an E19 run was live), and a branch switch changes what "hosted" means. Nothing in the repo is missing for the alternative: `compose.deploy.yaml` (images by digest, Docker secrets,
150 s drain), `scripts/deploy.sh` (validates digests, migrates first, `up -d --wait`, 5-minute health watch, automatic rollback, keeps `$SBAM_RELEASES/<id>/`), `release.env.example`, `restore-drill.sh`, runbooks `deploy.md`, `backup-restore.md`.
**Alternatives:** (a) a bespoke `release.sh` for this server, rejected: duplicates `deploy.sh`; (b) keep the dev layout and ask developers not to edit, rejected: nothing enforces it; (c) Kubernetes, rejected: no requirement it satisfies that Compose + digests does not.
**Decision.** Adopt `deploy.sh` for this server as the `dev` environment (runbook §5). Not executed: it re-platforms the live stack (secrets, images, cut-over) and needs approval. **Cost:** build of three images (~10 min), a registry (one already runs). **Risk:** the first cut-over; rollback is the previous release.

## Decision 2 — The CubeSandbox host installs from one commit and is configured by one file (T/S/P)

`ops/cubesandbox/install.sh` deploys a git commit as an immutable release (`git archive`; refuses a dirty tree), renders units from `@SERVICE_USER@/@HOST_ROOT@/@INSTALL_ROOT@`, builds its own SDK venv (the canary no longer
uses the BAM checkout's), keeps the last five releases and rolls back by an atomic link. Host-specific values were removed from the units (the canary carried `172.20.3.1` and `/srv/data/...`); they live in `/etc/digibull/cubesandbox.env`.
The template build inputs come from the release, so the template hash changes only on deploy. Evidence: `install.sh`, `cubesandbox-*.service`, `cubesandbox.env.example`.

## Decision 3 — A release manifest ties workers, template and infrastructure together (T/S/P)

The template build hash must agree between the workers (`TEMPLATE_BUILD_HASH` in `sbam_workers/sandbox/template_build.py`), the commit's harness (`scripts/sandbox_template_hash.py`) and the registered template.
CI checks the first two; nothing checked the third at deploy time, and an `ensure` run from a drifting checkout almost rebuilt the live template under the hosted workers (caught and held on 2026-12-04). `ops/cubesandbox/manifest.py` writes `release.json`
(commit, the three hashes, `gateway_api`, `evidence_api`, minimum CubeSandbox) and `install.sh` refuses a commit whose first two disagree. **Scope of the hash:** it covers the Dockerfile, the base-image digest and the staged in-VM harness closure only
(`scripts/sandbox_template_hash.py`); unrelated worker code and the judge are outside it (verified: the judge fix did not change it). The template-channel code was moved to `sbam_contracts/template_channel.py` precisely so it stays outside the closure and forces no rebuild.

## Decision 4 — Addresses live in configuration; clients use names (T/S/P)

Code review for literals (`grep` of `ops/`, `compose/sandbox-host/`, `scripts/cubesandbox-host.sh`): every listen address, token path, URL and port is an environment variable with a default; the only literal host addresses are defaults in
`cubesandbox.env.example`. The SDK accepts host names for both `CUBE_API_URL` and `CUBE_PROXY_NODE_IP` (rehearsed with a second gateway at `cubesandbox.test`), so developer configuration can be a name that survives a move. **Needed from the owner:** the private DNS zone
or tailnet names; none exists for this yet. The hosted-stack literals are listed in the runbook (sslip.io edge names tied to the edge IP, the bridge address `172.20.3.1`, the mock API's Docker address).

## Decision 5 — Hardware requirements are detected, not documented only (T/S/P)

`scripts/cubesandbox-host.sh preflight` checks `/dev/kvm` access, `vmx/svm`, whether the host is itself virtualised and nested KVM is on, CPU threads, free RAM and disk against the configured guest, required tools, the pinned upstream
checkout and free ports. It passes on this host and prints FAIL/WARN per item otherwise. Evidence in the script; output in the runbook rehearsal table.

## Decision 6 — Backups: the largest gap found, and the existing tool is the fix (T/S/P)

On this server the BAM databases and volumes are **not backed up**: the nightly `digibull-backup` dumps only postgres containers labelled `digibull.backup=postgres` (none is), and it excludes the Docker data root.
BAM's `scripts/backup.sh` (5 × `pg_dump -Fc`, `storage` and `cognee_data` tars, manifest, restic to an append-only rest-server) and `restore-drill.sh` already exist and are not installed here.
A manual set restored in 8 s into an isolated container with equal row counts (rehearsal). **Decision:** install BAM's tooling rather than extend the host job; needs a backup target and an owner decision (§6 of the runbook). Also noted: the restic job copies the
running CubeSandbox qcow2 (not crash-safe) and the decrypted vault path when mounted.

## Decision 7 — Vault stays manual and can move on its own (T)

Retained as instructed: LUKS2 with a passphrase, no key file, no TPM, no keyslot change. `cryptdisks*` are masked and `systemd-cryptsetup` is absent, so the volume is never opened at boot; `bam-vault` and `bam-stack` fail closed until `digibull-unlock-secure` runs. OpenBao's
container restart policy was set to `no` so the Docker daemon cannot start it against an empty directory before the mount. A move to a separate node is a quiescent copy plus unseal (runbook §4C) and needs the passphrase holder.

## Consequences and open items

- Not done (needs approval): adopting `deploy.sh` on this server; installing BAM backups; DNS names; the guest-image copy rehearsal (needs the guest stopped); a second machine or cloud rehearsal.
- Multi-host topology is supported by construction for CubeSandbox (the gateway sits with the guest; workers reach it by an authenticated HTTP name) and by the existing E16 design for BAM; neither introduces a new orchestrator.
