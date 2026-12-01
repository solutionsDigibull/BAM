import { afterEach, describe, expect, test, vi } from "vitest";

import { API_BASE } from "@/providers/data-provider";

import { fromServer, loadServerThread, saveServerThread, toServer } from "./assistantThread";

/** One server holding one thread per (user, project), with the API's If-Match rules: "0" before the first save. */
function installServer() {
  const store = new Map<string, { messages: unknown[]; version: number }>();
  const route = new RegExp(`^${API_BASE}/projects/([^/]+)/assistant-thread$`);
  const json = (status: number, body: unknown, etag?: string) =>
    new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json", ...(etag ? { etag } : {}) } });
  vi.stubGlobal("fetch", async (url: string, init: RequestInit = {}) => {
    const project = route.exec(String(url))?.[1];
    if (!project) return json(404, { code: "NOT_FOUND" });
    const row = store.get(project) ?? { messages: [], version: 0 };
    if ((init.method ?? "GET") === "GET") return json(200, { project_id: project, messages: row.messages }, `"${row.version}"`);
    const ifMatch = new Headers(init.headers).get("if-match");
    if (ifMatch !== `"${row.version}"`) return json(412, { code: "PRECONDITION_FAILED", status: 412, title: "stale" });
    const next = { messages: (JSON.parse(String(init.body)) as { messages: unknown[] }).messages, version: row.version + 1 };
    store.set(project, next);
    return json(200, { project_id: project, messages: next.messages }, `"${next.version}"`);
  });
  return store;
}

const chat = fromServer([
  { id: "m1", role: "user", text: "What blocks the SOW?", created_at: "2026-12-01T10:00:00.000Z" },
  { id: "m2", role: "assistant", text: "Upload at least one document.", created_at: "2026-12-01T10:00:01.000Z" },
]);

afterEach(() => vi.unstubAllGlobals());

describe("the assistant thread follows the account to every device", () => {
  test("test_memsync_t07_a_thread_round_trips_through_the_server_format", () => {
    expect(toServer(fromServer(toServer(chat)))).toEqual(toServer(chat));
    expect(toServer(chat).map(m => m.text)).toEqual(["What blocks the SOW?", "Upload at least one document."]);
  });

  test("test_memsync_t08_saved_on_one_device_loaded_on_another", async () => {
    installServer();
    expect(await loadServerThread("p1")).toBeNull(); // nothing saved yet
    await saveServerThread("p1", chat);
    const other = await loadServerThread("p1");
    expect(other && toServer(other)).toEqual(toServer(chat));
  });

  test("test_memsync_t09_a_stale_etag_is_refreshed_and_the_save_retried_once", async () => {
    const store = installServer();
    store.set("p2", { messages: [], version: 3 }); // another device saved three times
    await saveServerThread("p2", chat);
    expect(store.get("p2")?.version).toBe(4);
  });

  test("test_memsync_t10_only_the_branch_on_screen_is_saved", () => {
    const edited = fromServer([{ id: "m1b", role: "user", text: "edited" }]).messages[0]!; // a sibling of m1
    const forked = { headId: "m1b", messages: [...chat.messages, edited] };
    expect(toServer(forked).map(m => m.id)).toEqual(["m1b"]);
  });
});
