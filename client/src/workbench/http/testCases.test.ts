import { afterEach, describe, expect, test, vi } from "vitest";

import { API_BASE } from "@/providers/data-provider";
import { createSbamApi } from "./sbamApi";

const CASE = { id: "c1", name: "manual", input: { amount: 4 }, expected_terminal: "SUCCESS", kind: "FDE" };

afterEach(() => vi.unstubAllGlobals());

describe("FDE test-case writes", () => {
  test("POST, PUT and DELETE use the live routes and quote the loaded dataset hash in If-Match", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify(CASE), { status: 201 }))
      .mockResolvedValueOnce(new Response(JSON.stringify(CASE), { status: 200 }))
      .mockResolvedValueOnce(new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", fetchMock);
    const api = createSbamApi("project-1");
    const hash = "a".repeat(64);

    await api.addTestCase("workflow-1", "sub-1", { name: "manual", input: { amount: 4 }, expected_terminal: "SUCCESS" }, hash);
    await api.editTestCase("workflow-1", "sub-1", "case-1", { input: { amount: 5 } }, hash);
    await api.deleteTestCase("workflow-1", "sub-1", "case-1", hash);

    const calls = fetchMock.mock.calls;
    expect(String(calls[0]![0])).toBe(`${API_BASE}/projects/project-1/workflows/workflow-1/sub-skills/sub-1/tests/cases`);
    expect(calls[0]![1]).toMatchObject({ method: "POST", body: JSON.stringify({ name: "manual", input: { amount: 4 }, expected_terminal: "SUCCESS" }) });
    expect(new Headers(calls[0]![1]?.headers).get("If-Match")).toBe(`"${hash}"`);
    expect(String(calls[1]![0])).toBe(`${API_BASE}/projects/project-1/workflows/workflow-1/sub-skills/sub-1/tests/cases/case-1`);
    expect(calls[1]![1]).toMatchObject({ method: "PUT", body: JSON.stringify({ input: { amount: 5 } }) });
    expect(new Headers(calls[1]![1]?.headers).get("If-Match")).toBe(`"${hash}"`);
    expect(calls[2]![1]).toMatchObject({ method: "DELETE" });
    expect(new Headers(calls[2]![1]?.headers).get("If-Match")).toBe(`"${hash}"`);
  });
});
