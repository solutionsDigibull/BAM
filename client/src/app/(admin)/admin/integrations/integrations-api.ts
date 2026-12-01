// Admin · Tool Setup & Integrations (#1242): BAM's platform services in the UI team's grid. The rows are the live
// checks of `GET /preflight` (database, storage, workflow engine, sign-in, the model gateway and embeddings), so the
// Status is real. Read-only: a project's own secrets stay on its write-only Connections screen (ADR 0030).
import type { CheckStatus, Preflight, PreflightCheck } from "@/contracts";

import { day } from "@/components/admin-sheet";

export const SECTION = "Tool Setup & Integrations";
export const NOUN = "integrations";
export const SUMMARY = "Turning Tool Factory entries into configured, checked integrations.";

export type ColumnKey = "id" | "tool" | "category" | "connection" | "owner" | "updated" | "status";
export const COLUMNS: { key: ColumnKey; header: string; description: string }[] = [
  { key: "id", header: "Integration ID", description: "Unique identifier for the integration." },
  { key: "tool", header: "Tool", description: "Tool or service connected." },
  { key: "category", header: "Category", description: "Kind of tool, such as storage or AI." },
  {
    key: "connection",
    header: "Connection",
    description: "How the tool connects, such as API key or OAuth.",
  },
  { key: "owner", header: "Owner", description: "Role responsible for the integration." },
  {
    key: "updated",
    header: "Updated",
    description: "When the connection was last checked (dd-mm-yyyy).",
  },
  { key: "status", header: "Status", description: "Whether the integration is connected." },
];
export const HEADERS = COLUMNS.map((c) => c.header);

type Meta = { id: string; tool: string; category: string; connection: string };
// What each health check is, in the wireframe's words. A check BAM adds later still shows, with its own name.
const CATALOG: Record<string, Meta> = {
  chat_model: {
    id: "INT-01",
    tool: "Bifrost",
    category: "Model gateway",
    connection: "API key (provider key in Bifrost)",
  },
  embeddings: {
    id: "INT-02",
    tool: "Cognee embeddings",
    category: "Knowledge graph",
    connection: "Bifrost alias sbam-embed",
  },
  db: { id: "INT-03", tool: "PostgreSQL", category: "Database", connection: "Service account" },
  storage: {
    id: "INT-04",
    tool: "File storage",
    category: "Storage",
    connection: "Mounted volume",
  },
  temporal: {
    id: "INT-05",
    tool: "Temporal",
    category: "Workflow engine",
    connection: "Internal network",
  },
  keycloak_jwks: {
    id: "INT-06",
    tool: "Keycloak",
    category: "Sign-in",
    connection: "OpenID Connect",
  },
};

export const STATUS_TEXT: Record<CheckStatus, string> = {
  ok: "Connected",
  mock: "Mock (synthetic)",
  degraded: "Degraded",
  down: "Not connected",
};

export type Row = Record<ColumnKey, string> & { key: string; fix: string };

/** One row per health check, in the catalog's order, then any other check. */
export function rowsOf(report: Preflight): Row[] {
  const order = Object.keys(CATALOG);
  const checks = [...report.checks].sort(
    (a, b) => (order.indexOf(a.id) + 1 || 99) - (order.indexOf(b.id) + 1 || 99),
  );
  return checks.map((c: PreflightCheck, i) => {
    const meta = CATALOG[c.id];
    return {
      key: c.id,
      id: meta?.id ?? `INT-${String(order.length + i + 1).padStart(2, "0")}`,
      tool: meta?.tool ?? c.name,
      category: meta?.category ?? c.name,
      connection: meta?.connection ?? "-",
      owner: "Admin",
      updated: day(report.checked_at),
      status: STATUS_TEXT[c.status],
      fix: c.fix ?? "",
    };
  });
}
