import { describe, expect, test } from "vitest";
import { canDeleteTestCase, testCaseInputProblems, testCaseWriteFailure, testCasesReadOnly } from "./testCaseEditor";

describe("FDE test-case editor rules", () => {
  test("requires a JSON object and validates against the Sub-Skill schema", () => {
    const schema = { type: "object", properties: { amount: { type: "number" } }, required: ["amount"], additionalProperties: false };
    expect(testCaseInputProblems("{", schema)[0]?.message).toMatch(/Not valid JSON/);
    expect(testCaseInputProblems("[]", schema)[0]?.message).toMatch(/JSON object/);
    expect(testCaseInputProblems("{}", schema)).toContainEqual({ path: "/input/amount", message: "is required" });
    expect(testCaseInputProblems('{"amount":"bad"}', schema).length).toBeGreaterThan(0);
    expect(testCaseInputProblems('{"amount":1}', schema)).toEqual([]);
  });

  test("keeps at least three cases and hides writes for frozen evidence", () => {
    expect(canDeleteTestCase(3)).toBe(false);
    expect(canDeleteTestCase(4)).toBe(true);
    expect(testCasesReadOnly("CERTIFIED")).toBe(true);
    expect(testCasesReadOnly("FROZEN")).toBe(true);
    expect(testCasesReadOnly("SUPERSEDED")).toBe(true);
    expect(testCasesReadOnly("TESTING")).toBe(false);
    expect(testCasesReadOnly(undefined)).toBe(true);
  });

  test("explains stale, locked and minimum-case refusals", () => {
    expect(testCaseWriteFailure({ statusCode: 412 }).kind).toBe("stale");
    expect(testCaseWriteFailure({ statusCode: 428 }).kind).toBe("message");
    expect(testCaseWriteFailure({ statusCode: 423, problem: { code: "WORKFLOW_FROZEN" } }).text).toMatch(/workflow is frozen/i);
    expect(testCaseWriteFailure({ statusCode: 409, problem: { code: "WORKFLOW_BUILDING" } }).text).toMatch(/workflow is building/i);
    expect(testCaseWriteFailure({ statusCode: 409, problem: { code: "MIN_TEST_CASES" } }).text).toMatch(/3 test cases/);
  });
});
