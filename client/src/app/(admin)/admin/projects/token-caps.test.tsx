import { configure, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { capErrors } from "./token-caps-api";
import { TokenCapsDrawer } from "./token-caps-drawer";
import { fakeApi, problem, project, renderWithRefine } from "./test-harness";

const caps = {
  sub_skill_tokens: 200_000,
  workflow_tokens: 2_000_000,
  knowledge_tokens: 30_000_000,
  first_alert_pct: 50,
  second_alert_pct: 80,
};
const get = `GET /admin/projects/${project().id}/token-caps`;
const put = `PUT /admin/projects/${project().id}/token-caps`;
const current = (row_version = 0) => ({
  body: {
    caps: { ...caps, workflow_tokens: row_version ? 4_000_000 : caps.workflow_tokens },
    row_version,
    is_default: row_version === 0,
  },
  etag: `"${row_version}"`,
});
const show = (onSaved = vi.fn()) =>
  renderWithRefine(<TokenCapsDrawer project={project()} onClose={() => {}} onSaved={onSaved} />);
// Multi-step dialogs need rendering time on a shared regression worker.
configure({ asyncUtilTimeout: 8_000 });

afterEach(() => vi.unstubAllGlobals());

test.each([
  [{ sub_skill_tokens: 0 }, "sub_skill_tokens"],
  [{ workflow_tokens: 1.5 }, "workflow_tokens"],
  [{ knowledge_tokens: 1_000_000_001 }, "knowledge_tokens"],
  [{ sub_skill_tokens: 3_000_000 }, "sub_skill_tokens"],
  [{ second_alert_pct: 40 }, "second_alert_pct"],
])("rejects contract-invalid token caps: %j", (over, field) => {
  expect(capErrors({ ...caps, ...over })[field as keyof typeof caps]).toBeTruthy();
});

test("an ambiguous save retry retains the draft, version header and operation key", async () => {
  const onSaved = vi.fn();
  const { calls } = fakeApi({
    [get]: current(),
    [put]: [problem(503, "UNAVAILABLE", "Try later"), current(1)],
  });
  show(onSaved);
  const workflow = await screen.findByLabelText("Workflow token limit");
  fireEvent.change(workflow, { target: { value: "3000000" } });
  fireEvent.click(screen.getByRole("button", { name: "Save token limits" }));
  await screen.findByText("Try later");
  expect((workflow as HTMLInputElement).value).toBe("3000000");
  fireEvent.click(screen.getByRole("button", { name: "Save token limits" }));
  await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1));
  const writes = calls.filter((call) => call.method === "PUT");
  expect(writes).toHaveLength(2);
  const first = new Headers(writes[0]!.init.headers);
  expect(first.get("if-match")).toBe('"0"');
  expect(first.get("idempotency-key")).toMatch(/^[a-f0-9-]{36}$/);
  expect(new Headers(writes[1]!.init.headers).get("idempotency-key")).toBe(
    first.get("idempotency-key"),
  );
  expect(JSON.parse(writes[1]!.init.body as string).workflow_tokens).toBe(3_000_000);
}, 20_000);

test("stale saves load comparison values without discarding the edited draft", async () => {
  const onSaved = vi.fn();
  const { calls } = fakeApi({
    [get]: [current(), current(2)],
    [put]: [problem(412, "STALE_VERSION", "Changed"), current(3)],
  });
  show(onSaved);
  const workflow = await screen.findByLabelText("Workflow token limit");
  fireEvent.change(workflow, { target: { value: "3000000" } });
  fireEvent.click(screen.getByRole("button", { name: "Save token limits" }));
  fireEvent.click(await screen.findByRole("button", { name: "Compare latest settings" }));
  await screen.findByText("4,000,000");
  expect((workflow as HTMLInputElement).value).toBe("3000000");
  fireEvent.click(screen.getByRole("button", { name: "Save token limits" }));
  await waitFor(() => expect(onSaved).toHaveBeenCalled());
  const writes = calls.filter((call) => call.method === "PUT");
  expect(new Headers(writes[1]!.init.headers).get("if-match")).toBe('"2"');
  expect(new Headers(writes[1]!.init.headers).get("idempotency-key")).not.toBe(
    new Headers(writes[0]!.init.headers).get("idempotency-key"),
  );
});

test("expired cap reads offer session cleanup, with no editable form", async () => {
  fakeApi({ [get]: problem(401, "UNAUTHENTICATED") });
  show();
  expect((await screen.findByRole("link", { name: "Sign in again" })).getAttribute("href")).toBe(
    "/api/session/end",
  );
  expect(screen.queryByRole("button", { name: "Save token limits" })).toBeNull();
});

test("a permission change during editing blocks further saves", async () => {
  fakeApi({ [get]: current(), [put]: problem(403, "FORBIDDEN", "Permission revoked") });
  show();
  await screen.findByLabelText("Workflow token limit");
  fireEvent.click(screen.getByRole("button", { name: "Save token limits" }));
  await screen.findByText("You cannot change these token limits");
  expect(screen.getByRole("button", { name: "Save token limits" })).toHaveProperty(
    "disabled",
    true,
  );
});

test("server field errors stay attached to the edited input", async () => {
  const invalid = problem(422, "VALIDATION_ERROR", "Review the highlighted field");
  Object.assign(invalid.body as object, {
    errors: [{ path: "body.workflow_tokens", message: "Use the allowed project limit" }],
  });
  fakeApi({ [get]: current(), [put]: invalid });
  show();
  const workflow = await screen.findByLabelText("Workflow token limit");
  fireEvent.change(workflow, { target: { value: "3000000" } });
  fireEvent.click(screen.getByRole("button", { name: "Save token limits" }));
  await screen.findByText("Use the allowed project limit");
  expect(workflow).toHaveProperty("value", "3000000");
  expect(workflow.getAttribute("aria-invalid")).toBe("true");
});
