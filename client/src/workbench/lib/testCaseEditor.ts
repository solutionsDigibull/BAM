import { Validator, type Schema } from "@cfworker/json-schema";
import type { SubSkillState } from "@/contracts";

export const MIN_TEST_CASES = 3;
export const MIN_TEST_CASES_MESSAGE = "A Sub-Skill keeps at least 3 test cases.";
export const STALE_TEST_CASES_MESSAGE = "Someone else changed these test cases. Reload to see their version; nothing was overwritten.";
export const LOCKED_TEST_CASES_MESSAGE = "This Sub-Skill is certified, frozen, or superseded. Create a new version to change its test cases.";

const LOCKED: ReadonlySet<SubSkillState> = new Set(["CERTIFIED", "FROZEN", "SUPERSEDED"]);

export const testCasesReadOnly = (state: SubSkillState | undefined): boolean => state === undefined || LOCKED.has(state);
export const canDeleteTestCase = (count: number): boolean => count > MIN_TEST_CASES;

type FieldProblem = { path: string; message: string };
type ApiProblem = { statusCode?: number; message?: string; problem?: { code?: string; detail?: string; errors?: FieldProblem[] } };

const isObject = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

const quoted = (text: string) => /"([^"]+)"/.exec(text)?.[1];

function at(schema: unknown, pointer: string): unknown {
  return pointer
    .replace(/^#\/?/, "")
    .split("/")
    .filter(Boolean)
    .reduce<unknown>(
      (node, part) =>
        isObject(node) ? node[part.replace(/~1/g, "/").replace(/~0/g, "~")] : undefined,
      schema,
    );
}

const SUMMARY = new Set(["properties", "items", "prefixItems", "allOf", "$ref", "false"]);
const validators = new WeakMap<object, Validator>();

/** Validate JSON object inputs against the server-provided schema before sending; the server remains authoritative. */
export function testCaseInputProblems(text: string, schema: Record<string, unknown> | null): FieldProblem[] {
  let value: unknown;
  try {
    value = JSON.parse(text);
  } catch (error) {
    return [{ path: "/input", message: `Not valid JSON: ${(error as Error).message}` }];
  }
  if (!isObject(value)) return [{ path: "/input", message: "The input must be a JSON object" }];
  if (!schema) return [];

  let validator = validators.get(schema);
  if (!validator) {
    validator = new Validator(schema as Schema, "2020-12", false);
    validators.set(schema, validator);
  }
  const seen = new Set<string>();
  const problems: FieldProblem[] = [];
  const add = (path: string, message: string) => {
    const key = `${path} ${message}`;
    if (!seen.has(key)) {
      seen.add(key);
      problems.push({ path, message });
    }
  };
  for (const issue of validator.validate(value).errors) {
    const base = `/input${issue.instanceLocation.replace(/^#/, "")}`;
    if (issue.keyword === "required") {
      add(`${base}/${quoted(issue.error) ?? ""}`.replace(/\/$/, ""), "is required");
    } else if (issue.keyword === "additionalProperties") {
      const name = quoted(issue.error);
      const parent = at(schema, issue.keywordLocation.replace(/\/additionalProperties$/, ""));
      const declared = isObject(parent) && isObject(parent.properties) ? parent.properties : {};
      if (name && !(name in declared)) add(`${base}/${name}`, "is not declared by this Sub-Skill");
    } else if (!SUMMARY.has(issue.keyword)) {
      add(base, issue.error);
    }
  }
  return problems;
}

export function testCaseFieldProblems(error: unknown): FieldProblem[] {
  return (error as ApiProblem | null)?.problem?.errors ?? [];
}

export function testCaseWriteFailure(error: unknown): { kind: "stale" | "message"; text: string } {
  const apiError = error as ApiProblem | null;
  const status = apiError?.statusCode;
  const problem = apiError?.problem;
  if (status === 412) return { kind: "stale", text: STALE_TEST_CASES_MESSAGE };
  if (problem?.code === "RESOURCE_LOCKED") return { kind: "message", text: LOCKED_TEST_CASES_MESSAGE };
  if (problem?.code === "WORKFLOW_FROZEN") return { kind: "message", text: "This workflow is frozen. Create a new version to change its test cases." };
  if (problem?.code === "WORKFLOW_BUILDING") return { kind: "message", text: "This workflow is building. Wait for the build to finish before changing its test cases." };
  if (status === 428) return { kind: "message", text: "The test case request was missing its version check. Reload and try again." };
  if (status === 409 && problem?.code === "MIN_TEST_CASES") {
    return { kind: "message", text: MIN_TEST_CASES_MESSAGE };
  }
  return { kind: "message", text: problem?.detail ?? apiError?.message ?? "The test case could not be saved." };
}
