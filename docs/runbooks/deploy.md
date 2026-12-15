# Deploy and roll back a release (E16.4)

Every environment (dev, staging, prod VM) is deployed by `scripts/deploy.sh`, run as the VM's `deploy` user. The deploy workflow runs it over SSH through Netbird; an operator can also run it by hand. A release is one set of image digests (`compose/release.env.example`) plus the `compose/` folder of the same commit. Promotion deploys the same files to the next environment.

## On the VM

| Path | What |
|---|---|
| `/opt/sbam/releases/<id>/` | one folder per release: `compose/`, `release.env`, `migrate.log` |
| `/opt/sbam/releases/current` | the id of the release that is running |
| `/opt/sbam/releases/log.jsonl` | one JSON line per attempt: release, env, result, previous release, actor, times, images |
| `/etc/sbam/<env>.env` | the environment's settings (`compose/.env.example`, placeholders for secrets) |
| `/etc/sbam/secrets/` | Docker secret files (`scripts/check-secrets.sh`) |

The Compose project is always `sbam` (`name:` in `compose.yaml`), so every release uses the same data volumes.

## Runtime database credentials

Keep database passwords in their secret files. The runtime wrapper loads them and percent-encodes
only the password component when expanding `DATABASE_URL_TEMPLATE`, preserving the configured
host, database, driver and options. Reserved URL characters and Unicode passwords therefore
reach the database driver unchanged after URL decoding. Do not pre-encode the secret file.

The Python API/worker images using URL templates must provide `python3` and its standard library.
The encoder receives the password over stdin; neither the raw nor encoded value is passed as an
argument or logged. Encoding failure stops startup with a fixed diagnostic before the original
entrypoint runs. The wrapper still removes the consumed `*_FILE` pointers and template variable.

## The pipeline (`.github/workflows/deploy.yml`)

- **`main`, CI green → dev, automatic.** CI's `release-manifest` job writes `release.env`, one digest per image of that commit. The deploy runs with id `main-<sha>`.
- **Tag `vX.Y.Z` → staging (automatic), then production after approval.** The tag must point at a commit whose CI on `main` is green, and its manifest is promoted unchanged. Every environment runs the same digests, because a tag never rebuilds.
- **Each deploy job** (`deploy-env.yml` → `scripts/ci-deploy.sh`) runs in the GitHub environment of that name and does this:
  1. joins Netbird as a throwaway peer of group `ci-deploy`;
  2. copies `compose/` and `scripts/deploy.sh` of the commit, plus `release.env`, to the VM;
  3. runs `deploy.sh` there;
  4. probes `SMOKE_URLS`;
  5. writes the digests and the result to the job summary.

  Exit codes: 1 = refused or aborted before rollout, 2 = rolled back. Either one fails the job, and GitHub notifies about the failed job.

### One-time GitHub setup (repo admin)

Workflow files can't set these, so they live in **Settings → Environments**:

| Environment | Protection | Secrets | Variables |
|---|---|---|---|
| `dev` | none | `NB_SETUP_KEY`, `DEPLOY_SSH_KEY`, `DEPLOY_KNOWN_HOSTS`, `SBAM_ALERT_WEBHOOK_URL` | `NB_MANAGEMENT_URL`, `DEPLOY_HOST`, `DEPLOY_USER`, `SBAM_PROFILES`, `SMOKE_URLS` |
| `staging` | deployment branches/tags: `v*` | same names, staging values | same, staging values |
| `production` | **required reviewers: the platform team (≥ 1); "Prevent self-review" on**; deployment tags `v*` | same names, prod values | same, prod values |

- **`NB_SETUP_KEY`:** a reusable, **ephemeral** Netbird setup key that auto-assigns the group `ci-deploy`. Ephemeral peers disappear after the job. The policies are in `compose/netbird/policies.json`: SSH to the VMs, and the dev/staging portals for the smoke checks.
- **`DEPLOY_SSH_KEY`:** a private key used only for deploys, one per environment.
- **`DEPLOY_KNOWN_HOSTS`:** the VM's `ssh-keyscan` line, taken over Netbird. Host keys are checked strictly.
- **`SMOKE_URLS`:** for example `https://<portal>/ https://<auth>/realms/bullm/.well-known/openid-configuration`.

Check it by hand once:
- **T02:** push a tag. The `production` job waits with "Review required".
- **T05:** the person who pushed the tag gets no approve button. Record both in the release PR.

### One-time VM setup (platform)

- **Deploy user:** a `deploy` user, member of the `docker` group (that is root-equivalent, so only this key logs in as it). Its `authorized_keys` holds only the public half of `DEPLOY_SSH_KEY`.
- **Releases folder:** `install -d -o deploy -g deploy /opt/sbam/releases`.
- **Env file:** `/etc/sbam/<env>.env`, readable by `deploy` (mode `0640`, group `deploy`).
- **Secrets group and files:** `groupadd --gid 10100 sbam-secrets` once (the gid is `SBAM_SECRETS_GID`, default 10100). Every file in `/etc/sbam/secrets/` is `root:sbam-secrets`, mode `0440`
  (`install -m 0440 -o root -g sbam-secrets /dev/stdin /etc/sbam/secrets/<name> <<<"$(openssl rand -hex 32)"`); `scripts/check-secrets.sh` enforces it. Nobody else on the VM can read them.
- **Postgres TLS files:** `compose/postgres/gen-tls.sh` writes `postgres_ca`, `postgres_tls_cert` and `postgres_tls_key` as `root:sbam-secrets` `0440` as well (run it as root, with `SBAM_SECRETS_GID` set if it is not 10100). The postgres container cannot use them in place: the image drops to uid 70 with gosu, which discards the secrets group, so `compose/postgres/prepare-tls.sh` (as root, before the drop) copies the key and certificate to a postgres-owned tmpfs. A real isolated deployment found this; the original per-file `uid: "70"` is ignored by Compose outside Swarm.
- **Existing VMs, once:** files from the older layout are `root:root 0400`. Before the first deploy of this release run, as root: `chgrp sbam-secrets /etc/sbam/secrets/* && chmod 0440 /etc/sbam/secrets/*`, then `scripts/check-secrets.sh --env <env>` (it must print `OK`). Until that is done the services cannot read their secrets.
- **SSH:** sshd listens on the Netbird address only (`docs/runbooks/prerequisites.md`).

## Run it

```bash
SBAM_PROFILES=obs SBAM_DEPLOY_ACTOR=<who> SBAM_ALERT_WEBHOOK_URL=<operator webhook> \
  scripts/deploy.sh --env staging --id v1.4.0 --release release-v1.4.0.env --bundle <checkout of v1.4.0>
```

What it does, in order:
1. **Checks the digests.** Every `SBAM_*_IMAGE` must be `image@sha256:<64 hex>` and not the template's placeholder. Registry references may include a numeric port, such as `registry.internal:5000/sbam/api@sha256:<64 hex>`; mutable tags are rejected. If these digests are already running, it does nothing and exits 0. A re-run never recreates a container.
2. **Pulls, then runs `api-migrate`** with the new images. If the migration fails, it stops with exit 1. Nothing else has changed and the old version keeps serving.
3. **Runs `up -d --wait`.** Workers get SIGTERM: they stop polling and give running activities 120 s to finish (`bootstrap.DRAIN`). After `stop_grace_period: 150s`, Docker kills the container. A cancelled activity is retried by the new worker, since activities are idempotent.
4. **Watches the health for 5 min**, checking every 10 s (`WATCH_CHECKS` × `WATCH_INTERVAL`). Before rollout, it resolves the expected services and replica counts from the release Compose configuration and selected profiles. A bad check includes empty container output, a missing replica, a service that is starting, unhealthy or restarting, or a long-running service that exited even with code zero. Jobs referenced by a `service_completed_successfully` dependency may exit zero. Three bad checks in a row mean the release failed; one flap doesn't.
5. **Records the result.**
   - **Healthy:** `current` moves to the new release and the attempt is recorded as `deployed`.
   - **Failed:** it redeploys the previous release with that release's own compose files, records `rolled_back`, posts to `SBAM_ALERT_WEBHOOK_URL` and exits 2.

It never runs `down`, `-v`, a volume command or an Alembic downgrade. Data volumes and frozen artifacts are never touched.

**Migrations must be expand/contract.** A release only adds columns and tables, and its code still works with the previous schema. Drops come in a later release, once no running version reads them. That is what lets a rollback swap only the app images.

## Routing-ready preconditions (central authority is not enforced by a plain migrate)

The central-authority and JOB-authority tables exist after `migrate`, but a default database is **not** authority-enforced, and a control can
be silently off. Do not call an environment routing-ready or authority-enforced until **all** of these hold, each verified (not assumed).
In this checkpoint **none is enforced automatically**; the checks below are manual. Keep them after any automated gate lands.

1. **Legacy runtime access revoked.** Migration 0068 gives `sbam_app` full DML on every `sbam` table plus default privileges, and nothing in
   migrate, startup or deploy revokes it. `revoke_legacy_runtime` (`tenancy/provisioning.py`) must have run (today only
   `scripts/e2e/provision_routing.py` calls it), and this query, run as a superuser or the schema owner, must return **no rows**:

   ```sql
   SELECT t.name AS table_name, p.priv, has_table_privilege('sbam_app', format('sbam.%I', t.name), p.priv) AS granted
   FROM (VALUES ('customer_session_leases'), ('customer_session_operations'), ('tenant_principal_bindings'),
                ('customer_security_epochs'), ('customer_session_admissions')) AS t(name)
   CROSS JOIN (VALUES ('INSERT'), ('UPDATE'), ('DELETE')) AS p(priv)
   WHERE has_table_privilege('sbam_app', format('sbam.%I', t.name), p.priv);
   ```

2. **Session enforcement resolves ON.** The session gate (which also enforces operator revocation through `operator_admit_v1`) is installed only
   when `SESSION_ENFORCEMENT=on`, or `auto` with a `SBAM_ENV` that is not a dev name (`core/settings.py` `deployed_env`, `main.py`). Nothing
   refuses `off`. Set `SESSION_ENFORCEMENT=on` explicitly and check the running container's environment; with `off`, a revoked operator or
   tenant session passes on its token alone.
3. **Authority routines match the reviewed source, JOB routines installed and granted.** Not checkable from this checkpoint: there is no
   routine-body drift check yet, and the JOB routines (`bam_auth.job_*`) have no behavioural tests. Treat the JOB authority as not ready.
4. **The realm is hardened and emits `acr`** (DEC-MFA=all, ADR 0060: every session reaches acr 2, FDE included). A fresh realm gets it from
   `render_realm.py` (default `--mfa all`); an EXISTING realm only through `harden_realm.py`, because `--import-realm` skips it. Gate, read-only
   (exit 1 and the list of differences unless the realm already has the required-OTP `browser-mfa` flow, `acr.loa.map`, and the `acr` scope on the
   portal clients):

   ```
   KEYCLOAK_ADMIN_PASSWORD=... python compose/keycloak/harden_realm.py --url <keycloak> --mfa all --blacklist-mounted --verify
   ```

   `scripts/e2e/routing_stack.sh` applies and then verifies this before it reports the stack up. An environment is not routing-ready until it passes.

## Release 2026-12-15 specifics

This release (`docs/RELEASE-2026-12-15.md`) is the reconciliation of `integration/local-20261211` into `dev`. Before the first deploy of it:

- **Migrations.** The head is `0123_super_admin_grants` and `api-migrate` runs the chain from the target's current revision (`docs/security/migration-compatibility.md`). `0122` is a no-op merge. `0123` leaves `super_admin_grants` empty: add the first operator by SQL before anyone needs a super-admin route (`docs/runbooks/tenant-and-super-admin-bootstrap.md`).
- **Settings.** `JOINED_COMMANDS=required` and `DB_ROUTING=on` are mandatory in a deployed environment; the API refuses to start otherwise (`docs/security/deployment-prerequisites-routing.md`). `SESSION_ENFORCEMENT=on` remains a manual check (precondition 2 above).
- **Do not enable** the finance gateway: it is pre-activation by owner decision. The daily retention purge (`purge_document`) is already scheduled by the ingest worker and needs no action. There is no HTTP erase route: user erasure is the operator CLI `tenant_cli erase-user` only.
- **Rollback.** `deploy.sh` rolls back images only. After `0123` a rollback runs the previous images against the newer schema; compatibility of the previous images was not verified for this release.
- **Not exercised.** No deploy, rollback drill or live migration was run for this reconciliation.

## Rollback drill (E16.4-T03)

On staging, deploy a release whose API cannot become ready, for example one with `SBAM_API_IMAGE` pointing at an image whose `/health/ready` returns 503. Expected:
- `deploy.sh` exits 2 within 10 min;
- `cat /opt/sbam/releases/current` is still the previous id;
- `docker compose ps` is healthy;
- the last line of `log.jsonl` is `"result": "rolled_back"`;
- the alert arrived.

Record the run in the release PR.

## Roll back by hand

Deploy the previous release again: `scripts/deploy.sh --id <previous id> --release /opt/sbam/releases/<previous id>/release.env --bundle /opt/sbam/releases/<previous id>`. It takes the same path, and its digests are already pulled.

If `log.jsonl` shows `rollback_failed`, the previous release is unhealthy too. Check `docker compose ps` and the service logs, then escalate to the platform on-call.

## How secrets reach the containers (and how to rotate them)

Docker Compose ignores a secret's `uid`, `gid` and `mode` outside Swarm ("not supported outside Swarm mode and will be ignored"): the file keeps the owner and mode it has on the VM. So the files are
`root:sbam-secrets 0440`, and `compose.deploy.yaml` gives every service that mounts secrets the supplementary group (`group_add: ["${SBAM_SECRETS_GID:-10100}"]`). A service runs as its own non-root user (10001, 1000, ...),
reads only the secrets it mounts, through that group; `compose/secrets/with-secrets.sh` turns each `NAME_FILE` into `NAME` for its own process tree only. No file is world-readable, no container runs as root for this.
`scripts/compose_lint.py` (rule R8) fails a deploy overlay that declares the ignored attributes or mounts secrets without the group.

- **Rotation.** Write the new file atomically (`install -m 0440 -o root -g sbam-secrets /dev/stdin <name>.new && mv -f <name>.new <name>`), then recreate the services that mount it
  (`docker compose ... up -d --force-recreate <service>`; secrets are read at start). A database password changes in PostgreSQL first (`ALTER ROLE`), then the file, then the services; the tusd hook secret and the upload-token key
  must stay different (`check-secrets.sh`).
- **Startup order.** The secret files exist before Docker starts the stack (they are on `/etc`, not on a mount that comes later). On a host with an encrypted secrets volume, OpenBao starts only after that volume is unlocked
  (`docs/runbooks/openbao-boot.md`, `bam-vault.service`) and the stack requires it.
- **What belongs where.** These files are the *bootstrap* secrets a service needs to start (database passwords, signing keys). Per-project connection secrets are delivered at runtime from OpenBao (ADR 0030, ADR 0051), not from files.
