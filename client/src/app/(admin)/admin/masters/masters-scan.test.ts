import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import { fakeApi, problem } from "../projects/test-harness";
import { runScan, SCAN_FIRST_POLL_MS, SCAN_MAX_WAIT_MS, SCAN_POLL_MS } from "./masters-api";
import { SCAN_ID } from "./test-fixtures";

// #609 (N02B-T12..T16): the one polling helper under the import wizard, the document upload and Add files.
const POST = "POST /admin/master-documents";
const GET = `GET /admin/masters/scans/${SCAN_ID}`;
const now = "2026-11-23T10:00:00Z";
const accepted = {
  status: 202,
  body: { scan_id: SCAN_ID, kind: "DOCUMENT", state: "QUEUED", run: {} },
};
const status = (state: string, over: Record<string, unknown> = {}) => ({
  body: { scan_id: SCAN_ID, kind: "DOCUMENT", state, created_at: now, updated_at: now, ...over },
});
const form = () => {
  const f = new FormData();
  f.append("file", new File(["x"], "a.txt"));
  return f;
};

beforeEach(() => vi.useFakeTimers());
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("runScan (#609)", () => {
  test("resuming an accepted operation reads only its status", async () => {
    const { calls } = fakeApi({ [GET]: status("DONE", { document: { id: "d1" } }) });
    const done = runScan("admin/master-documents", form(), { resumeScanId: SCAN_ID });
    await vi.advanceTimersByTimeAsync(SCAN_FIRST_POLL_MS);
    expect((await done).document).toEqual({ id: "d1" });
    expect(calls.map((call) => call.method)).toEqual(["GET"]);
  });

  test("reports the accepted reference before a polling failure", async () => {
    fakeApi({ [POST]: accepted, [GET]: problem(503, "UNAVAILABLE") });
    const onAccepted = vi.fn();
    const done = runScan("admin/master-documents", form(), {
      onAccepted,
      idempotencyKey: SCAN_ID,
    }).catch((error) => error);
    await vi.advanceTimersByTimeAsync(SCAN_FIRST_POLL_MS);
    expect(onAccepted).toHaveBeenCalledWith(SCAN_ID);
    expect(await done).toMatchObject({ statusCode: 503 });
  });

  test("n02b_t12 sends Prefer and a fresh Idempotency-Key, then polls every 1.5 s until DONE", async () => {
    const { calls, fetchMock } = fakeApi({
      [POST]: accepted,
      [GET]: [status("QUEUED"), status("RUNNING"), status("DONE", { document: { id: "d1" } })],
    });
    const seen: string[] = [];
    const done = runScan("admin/master-documents", form(), {
      onProgress: (p) => seen.push(p.state),
    });
    await vi.advanceTimersByTimeAsync(SCAN_FIRST_POLL_MS);
    expect(calls.filter((c) => c.method === "GET")).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(SCAN_POLL_MS);
    expect(calls.filter((c) => c.method === "GET")).toHaveLength(2);
    await vi.advanceTimersByTimeAsync(SCAN_POLL_MS);
    expect((await done).document).toEqual({ id: "d1" });
    const headers = new Headers(calls[0]!.init.headers);
    expect(headers.get("prefer")).toBe("respond-async");
    expect(headers.get("idempotency-key")).toMatch(/^[0-9a-f-]{36}$/);
    expect(seen).toEqual(["QUEUED", "QUEUED", "RUNNING"]);
    // a second upload sends another key
    fetchMock.mockClear();
    const again = runScan("admin/master-documents", form());
    const key = () => new Headers(fetchMock.mock.calls[0]![1]!.headers).get("idempotency-key");
    await vi.advanceTimersByTimeAsync(1);
    expect(key()).not.toBe(headers.get("idempotency-key"));
    again.catch(() => {});
  });

  test("n02b_t13 FAILED throws the problem+json, and polling stops", async () => {
    const { calls } = fakeApi({
      [POST]: accepted,
      [GET]: status("FAILED", {
        error: {
          title: "MALWARE",
          status: 422,
          code: "MALWARE",
          detail: "The file contains malware",
        },
      }),
    });
    const done = runScan("admin/master-documents", form());
    const caught = done.catch((e: unknown) => e);
    await vi.advanceTimersByTimeAsync(SCAN_FIRST_POLL_MS);
    expect(await caught).toMatchObject({
      statusCode: 422,
      message: "The file contains malware",
      problem: { code: "MALWARE" },
    });
    await vi.advanceTimersByTimeAsync(SCAN_POLL_MS * 3);
    expect(calls.filter((c) => c.method === "GET")).toHaveLength(1);
  });

  test("n02b_t14 a 403 on the POST or a 404 on the status is the server's problem, not a retry", async () => {
    fakeApi({ [POST]: problem(403, "FORBIDDEN", "Admins only") });
    await expect(runScan("admin/master-documents", form())).rejects.toMatchObject({
      statusCode: 403,
    });
    fakeApi({ [POST]: accepted, [GET]: problem(404, "NOT_FOUND", "No such scan") });
    const caught = runScan("admin/master-documents", form()).catch((e: unknown) => e);
    await vi.advanceTimersByTimeAsync(SCAN_FIRST_POLL_MS);
    expect(await caught).toMatchObject({ statusCode: 404, message: "No such scan" });
  });

  test("n02b_t15 gives up after the maximum wait with a clear message", async () => {
    const { calls } = fakeApi({ [POST]: accepted, [GET]: status("RUNNING") });
    const caught = runScan("admin/master-documents", form()).catch((e: unknown) => e);
    await vi.advanceTimersByTimeAsync(SCAN_MAX_WAIT_MS + SCAN_POLL_MS);
    expect(await caught).toMatchObject({
      statusCode: 408,
      message: expect.stringMatching(/Still scanning after 5 minutes/),
    });
    const polls = calls.filter((c) => c.method === "GET").length;
    await vi.advanceTimersByTimeAsync(SCAN_POLL_MS * 5);
    expect(calls.filter((c) => c.method === "GET")).toHaveLength(polls);
  });

  test("n02b_t16 an abort (unmount, Cancel) ends the poll at once", async () => {
    const { calls } = fakeApi({ [POST]: accepted, [GET]: status("RUNNING") });
    const controller = new AbortController();
    const caught = runScan("admin/master-documents", form(), { signal: controller.signal }).catch(
      (e: unknown) => e,
    );
    await vi.advanceTimersByTimeAsync(SCAN_FIRST_POLL_MS);
    controller.abort();
    expect(await caught).toMatchObject({ name: "AbortError" });
    const polls = calls.filter((c) => c.method === "GET").length;
    await vi.advanceTimersByTimeAsync(SCAN_POLL_MS * 5);
    expect(calls.filter((c) => c.method === "GET")).toHaveLength(polls);
  });
});
