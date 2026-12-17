import { execFileSync } from "node:child_process";

import { expect } from "@playwright/test";

// E-RB.6 (#1575): stops/starts one Compose-managed container directly by name (`docker stop`/`docker
// start`, no `docker compose`) — the same choice client/e2e/keycloak.spec.ts makes when
// E2E_KEYCLOAK_CONTAINER names a container (E2.5-T08). This is deliberate, not a shortcut:
// `docker compose start <service>` re-evaluates the whole Compose dependency graph (`depends_on`
// conditions), which re-runs every one-shot init container (api-migrate, api-seed, storage-init,
// temporal-namespace, db-roles) even though they already ran — tried first, and it cascades through
// a multi-minute migrate/seed cycle every time (TD §20.3.6 lists them as one-shot). A raw `docker
// stop`/`start` touches only the one named container, which matters here: the dev stack (`make up`)
// is shared, and other sessions' own "stack" Playwright runs can be using it at the same moment.
const CONTAINERS = {
  "sbam-api": process.env.E2E_API_CONTAINER ?? "sbam-sbam-api-1",
  postgres: process.env.E2E_PG_OUTAGE_CONTAINER ?? "sbam-postgres-1",
  temporal: process.env.E2E_TEMPORAL_CONTAINER ?? "sbam-temporal-1",
} as const;

export type OutageService = keyof typeof CONTAINERS;

export function stopService(service: OutageService): void {
  execFileSync("docker", ["stop", CONTAINERS[service]], { stdio: "inherit" });
}

export function startService(service: OutageService): void {
  execFileSync("docker", ["start", CONTAINERS[service]], { stdio: "inherit" });
}

const API_HEALTH_URL = process.env.E2E_API_HEALTH_URL ?? "http://127.0.0.1:8917/health/ready";

/**
 * Polls sbam-api's combined readiness (db, storage, temporal, keycloak_jwks — see
 * server/api/sbam_api/core/health.py) until it reports healthy, so a test never moves on to its
 * next step with a half-recovered stack, whichever dependency it just restarted.
 */
export async function waitApiReady(timeout = 240_000): Promise<void> {
  await expect
    .poll(
      async () => {
        try {
          return (await fetch(API_HEALTH_URL)).status;
        } catch {
          return 0;
        }
      },
      { timeout, intervals: [3_000] },
    )
    .toBe(200);
}
