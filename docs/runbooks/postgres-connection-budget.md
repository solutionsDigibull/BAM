# Postgres connection budget

One Postgres server (`postgres:16.15-alpine`) serves the API, six Temporal workers, Temporal, Keycloak and
(profile `obs`) Langfuse. Until this runbook it ran on the image default (`max_connections=100`, 3 reserved),
with no written budget, while the worst case of the application alone was larger than that. This page is the
budget; `make pg-budget` (`scripts/ci/pg_connection_budget.py`) re-derives it from the compose files and the
code defaults and fails when it no longer holds.

Status: **arithmetic from configuration and code defaults, not a load measurement.** Nothing here was observed
on a running Postgres (see "Needs measurement").

## Settings

| Where | Setting | Value |
| --- | --- | --- |
| `compose/compose.yaml` postgres `command` | `max_connections` | 320 |
| `compose/compose.yaml` postgres `command` | `superuser_reserved_connections` | 5 |
| `compose/compose.deploy.yaml` postgres `command` (replaces the base command, so it repeats both) | same two | 320 / 5 |
| `compose/postgres/roles.sh` `ROLE_CONNECTION_LIMITS` | `ALTER ROLE .. CONNECTION LIMIT` | `sbam_app=140 sbam=5 keycloak=25 langfuse=40` (temporal is deliberately uncapped, see below) |
| `compose/compose.yaml` keycloak | `KC_DB_POOL_MAX_SIZE` | 20 |
| `compose/compose.yaml` temporal | `SQL_MAX_CONNS` (per store) | 20 |

The dev, staging and prod overlays only set cpu and memory on postgres, so they inherit the base command.
`roles.sh` runs on a fresh volume (from `init.sh`) and on every `up` through the `db-roles` one-shot, so the
limits also reach existing volumes. A role limit counts the role's connections across all databases.

## Arithmetic

Worst case means every pool is at `pool_size + max_overflow` at the same moment. Real concurrency is far lower
and exhaustion has not been observed; the point is that the configuration could not be defended before.

Per process (legacy engine, `DB_ROUTING=off`, the default, nothing in compose changes it):

| Process | Engine | Pool + overflow | Source |
| --- | --- | --- | --- |
| API (one uvicorn process, two sockets) | `api_engine` | 10 + 20 = 30 | `core/settings.py` `database_pool_size`, `database_max_overflow`; `compose.yaml` `DATABASE_POOL_SIZE`, `DATABASE_MAX_OVERFLOW` |
| API | readiness engine | 1 + 0 = 1 | `core/health.py` `_probe_pool` (spread into `make_engine`); the checker reads it from there |
| API | build-idle gauge | 1 + 0 = 1 | `core/build_metrics.py` |
| each of 6 workers | mirror engine | 5 + 10 = 15 (SQLAlchemy default, still unreduced) | `workers/settings.py` `database_pool_size`, `database_max_overflow`; `compose.yaml` `*worker-env` anchor `DATABASE_POOL_SIZE`/`DATABASE_MAX_OVERFLOW`, read from the worker-only `WORKER_DATABASE_POOL_SIZE`/`WORKER_DATABASE_MAX_OVERFLOW` (never the API's `DATABASE_POOL_SIZE`) |

Fixed allowances (the `Budget inputs` table below):

| Consumer | Connections | Basis |
| --- | --- | --- |
| Temporal | at least 2 stores x 20 + 1 schema job = 41 (a floor) | `SQL_MAX_CONNS` per store; 28 + 4 were seen idle on 2026-12-04. **Not a ceiling:** each Temporal service opens its own pool per store, and a role cap of 45 was exceeded in CI on 2026-12-10 (`too many connections for role "temporal"`). The `temporal` role is therefore uncapped until its real peak is measured with `pg_stat_activity` on a running stack. |
| Keycloak | 20 | `KC_DB_POOL_MAX_SIZE`; the version default is 100, which is why it is now explicit |
| Langfuse (web + worker) | 40 | quota from the hosting-lab sizing (not measured here); enforced by the role limit, not derived from its Prisma pool |
| `sbam` owner role (migrations, seed) | 5 | one-shots |

Routing modes (`DB_ROUTING`, off by default): `core/settings.py` `db_routing_connection_budget` = 24 sockets per
API process, `workers/settings.py` = 8 per worker, each through per-tenant LOGIN roles. In `shadow` the API also
keeps the legacy engine (`db/session.py` `build_sessions`). Platform LOGIN engines (`db/platform_access.py`,
pool 1 + overflow 1) exist per process when `workspace_config` / `platform_jobs_config` are set.

| Scenario | API | Workers (6) | Fixed | Total |
| --- | --- | --- | --- | --- |
| A, legacy (default) | 30 + 1 + 1 = 32 | 90 | 106 | 228 |
| B, API `shadow`, workers legacy | 24 + 32 + 2 = 58 | 90 | 106 | 254 |
| C, routing `on` everywhere | 24 + 1 + 1 + 2 = 28 | 6 x (8 + 2) = 60 | 106 | 194 |

(`Fixed` = 41 + 20 + 40 + 5 = 106.) Allowed = `max_connections` - reserved - headroom, where headroom is
`headroom_percent` of the ordinary slots, kept free for backups, `psql`, `db-roles` and other one-shots:
320 - 5 = 315 ordinary slots, 10 % = 32, so 283 usable. Scenario B is the binding one at 254; `make pg-budget`
prints the smallest `max_connections` that passes each scenario (A 259, B 288, C 221 with these pools). 320 is
kept, not lowered to 288: the modelled Temporal demand is a floor and the real stack was seen above it (see
"Needs measurement"), and `max_connections` needs a restart. Lower it only after measuring Temporal's peak.

`sbam_app` is the role both the API and the workers use in legacy mode: 32 + 90 = 122, limit 140. The limit has to
stay at or above that demand: a role over its limit fails at connect (`too many connections for role`), it does
not queue the way a full SQLAlchemy pool does. Sum of the role limits + reserved = 210 + 5 = 215 <= 320, so the
limited roles can never take every slot; tenant LOGIN roles (routing) have no per-role limit and are bounded only
by the per-process budgets above (`tenancy/connection_budget.py`).

## Relationship to the tenancy connection budget

`tenancy/connection_budget.py` (`PrincipalConnectionBudget`) is a **per-process** admission counter for the
per-principal pools of the routing path (limit 1..32, per tenant <= limit). It counts real sockets inside one
process, is fork-safe, and its own docstring says it does not enforce a cluster-wide PostgreSQL limit or reserve
vendor connections. This runbook is the cluster layer above it: process limits (the 24 and 8 above, the pool
defaults) multiplied by the number of processes, plus vendors, against `max_connections`. Raising a per-process
budget in `core/settings.py` or `workers/settings.py` therefore has to be followed by re-running `make pg-budget`.
The checker reads those defaults from the code, so it sees the change.

## How to change it

1. Change a pool default, a worker count, a vendor pool or `max_connections` (both compose files) or a
   `ROLE_CONNECTION_LIMITS` entry.
2. Run `make pg-budget`. It prints the table and the smallest `max_connections` that would pass per scenario.
3. Update the tables on this page (the `Budget inputs` table is parsed by the checker; the rest is prose and has
   to be kept in step by hand).
4. `max_connections` and `superuser_reserved_connections` need a Postgres **restart**
   (`docker compose up -d postgres` recreates it); role limits apply on the next `db-roles` run, no restart.
5. Do not raise `max_connections` instead of fixing pools without checking RAM (below).

The readiness engine (1 + 0) was already what ran; the checker used to model it as SQLAlchemy's 5 + 10 because
it looked for `pool_size=` only in the `make_engine(...)` call text and the arguments come from `_probe_pool`.
It now follows the `**helper(...)` it spreads, and fails (exit 2) rather than guess when a pool argument is not
an integer literal. That correction alone took scenario A from 242 to 228 and B from 268 to 254; no pool in the
running code changed.

## Needs measurement

- Postgres memory: a backend costs private memory per active connection (plus `work_mem` per sort/hash), and
  `max_connections` also sizes some shared structures. Dev postgres is capped at 1 GB, staging 2 GB, prod 4 GB
  (`compose.dev|staging|prod.yaml`). 320 is a ceiling, not an allocation, and real use is far below it, but the
  RSS of a loaded backend was not measured here. Check `docker stats` and `pg_stat_activity` under
  `scripts/e2e/real_stack.sh` load before staging.
- Actual peak per role: `select usename, count(*) from pg_stat_activity group by 1` under load, and
  `SHOW max_connections;` / `SHOW superuser_reserved_connections;` after the restart.
- That Temporal 1.31.3 honours `SQL_MAX_CONNS` and Keycloak 26.8 honours `KC_DB_POOL_MAX_SIZE` (both taken from
  the products' documented settings, not verified against a running container here).
- Langfuse's real connection use (the 40 is a quota, not a measurement) and whether `langfuse` needs more.
- `roles.sh` against a live server: it was syntax-checked only (`sh -n`).

## Budget inputs

Parsed by `scripts/ci/pg_connection_budget.py`. Keep the `key` names; values are integers.

<!-- pg-budget:inputs -->
| key | value | basis |
| --- | --- | --- |
| headroom_percent | 10 | share of ordinary slots kept free for backup, psql, db-roles, one-shots |
| api_processes | 1 | `serve.py` runs one uvicorn process |
| sqlalchemy_default_pool | 5 | SQLAlchemy `QueuePool` default `pool_size` |
| sqlalchemy_default_overflow | 10 | SQLAlchemy `QueuePool` default `max_overflow` |
| temporal_stores | 2 | `temporal` and `temporal_visibility` databases |
| temporal_default_max_conns | 20 | used only when compose does not set `SQL_MAX_CONNS` |
| temporal_schema_job | 1 | `temporal-schema` one-shot |
| keycloak_default_pool_max | 100 | Keycloak default, used only when compose does not set `KC_DB_POOL_MAX_SIZE` |
| langfuse_connections | 40 | web + worker quota (hosting lab doc); equals the `langfuse` role limit |
| owner_role_connections | 5 | `sbam` role: api-migrate, api-seed |
| platform_engine_connections | 2 | `platform_access.py` pool 1 + overflow 1, per process, routing only |
<!-- /pg-budget:inputs -->
