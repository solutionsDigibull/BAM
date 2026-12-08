// #1467 (DIG-31, DIG-9): a rule cannot be created empty or saved without its Rule / Type / Description, and a 422
// from the API shows on the field it names, never as raw "payload.rule_id: ..." text.
import { configure, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

import type { MasterTypeInfo } from "@/contracts";

import { fakeApi, renderWithRefine } from "../projects/test-harness";
import { RuleDrawer } from "./rule-drawer";

const INFO: MasterTypeInfo = {
  master_type: "RULES",
  tab: "Rules",
  editable: true,
  row_label_prefix: "RULE-",
  payload_schema: {},
  columns: [
    { field: "rule_id", header: "Rule ID", description: "" },
    { field: "rule_type_description", header: "Rule / Type / Description", description: "" },
    { field: "source_evidence", header: "Source / Evidence", description: "" },
  ],
};
const CREATE = "POST /admin/masters/RULES";
const REQUIRED = "Rule / Type / Description is required";

configure({ asyncUtilTimeout: 4_000 });
afterEach(() => vi.unstubAllGlobals());

function open() {
  const onSaved = vi.fn();
  renderWithRefine(<RuleDrawer info={INFO} onClose={() => {}} onSaved={onSaved} />);
  const drawer = screen.getByRole("dialog");
  const create = () => fireEvent.click(within(drawer).getByRole("button", { name: "Create" }));
  const type = (label: string, value: string) =>
    fireEvent.change(within(drawer).getByLabelText(label, { selector: "textarea" }), {
      target: { value },
    });
  return { drawer, create, type, onSaved };
}

describe("#1467 a rule needs its description", () => {
  test("t04 Create with every field empty shows the required message and sends nothing", async () => {
    const { calls } = fakeApi({});
    const { create, onSaved } = open();
    create();
    expect(await screen.findByText(REQUIRED)).toBeDefined();
    expect(calls.filter((c) => c.method === "POST")).toHaveLength(0);
    expect(onSaved).not.toHaveBeenCalled();
  });

  test("t05 a description of only spaces is refused the same way", async () => {
    const { calls } = fakeApi({});
    const { create, type } = open();
    type("Rule / Type / Description", "   ");
    create();
    expect(await screen.findByText(REQUIRED)).toBeDefined();
    expect(calls.filter((c) => c.method === "POST")).toHaveLength(0);
  });

  test("t06 a 422 shows on the field it names, without the payload path", async () => {
    fakeApi({
      [CREATE]: {
        status: 422,
        body: {
          type: "about:blank",
          title: "Invalid master entry",
          status: 422,
          code: "VALIDATION_ERROR",
          errors: [
            {
              path: "payload.rule_id",
              message: "Rule ID is required: one line of at most 64 characters",
            },
          ],
        },
      },
    });
    const { create, type, onSaved } = open();
    type("Rule / Type / Description", "Policy: every quote names its currency");
    create();
    expect(
      await screen.findByText("Rule ID is required: one line of at most 64 characters"),
    ).toBeDefined();
    expect(screen.queryByText(/payload\.rule_id/)).toBeNull();
    expect(onSaved).not.toHaveBeenCalled();
  });

  test("a rule with a description is created", async () => {
    const { calls } = fakeApi({
      [CREATE]: {
        status: 201,
        body: { id: "e1", row_label: "RULE-CUSTOM-001", version: 1, payload: {} },
      },
    });
    const { create, type, onSaved } = open();
    type("Rule / Type / Description", "Policy: every quote names its currency");
    create();
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    const sent = JSON.parse(String(calls.find((c) => c.method === "POST")!.init.body)) as {
      payload: Record<string, unknown>;
    };
    expect(sent.payload.rule_type_description).toBe("Policy: every quote names its currency");
  });
});
