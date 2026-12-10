// #1469 (DIG-33, AMS-ORG-05): a refused duplicate id says so on the id field, never "someone else changed this".
import { configure, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

import { ApiErrorState, CONFLICT_MESSAGE } from "@/components/ui-kit";
import type { MasterTypeInfo } from "@/contracts";

import { fakeApi, renderWithRefine } from "../projects/test-harness";
import { MasterTable } from "./master-table";

const ORG: MasterTypeInfo = {
  master_type: "ORGANIZATION",
  tab: "Organisations",
  editable: true,
  row_label_prefix: "ORG-",
  payload_schema: {},
  columns: [
    { field: "org_id", header: "Org ID", description: "" },
    { field: "company_type", header: "Company / Type", description: "" },
  ],
};

configure({ asyncUtilTimeout: 4_000 });
afterEach(() => vi.unstubAllGlobals());

describe("#1469 duplicate ids and 409 messages", () => {
  test("t03 a duplicate Org ID on Create shows 'already exists' on the Org ID field", async () => {
    fakeApi({
      "GET /admin/masters/ORGANIZATION": { body: { items: [] } },
      "POST /admin/masters/ORGANIZATION": {
        status: 409,
        body: {
          type: "about:blank",
          title: "This master already has an entry with this id",
          status: 409,
          code: "CONFLICT",
          detail: "ORG-HQ-01 exists; add a version to it instead.",
        },
      },
    });
    renderWithRefine(<MasterTable info={ORG} />);
    fireEvent.click(await screen.findByRole("button", { name: /Add Row/ }));
    const drawer = await screen.findByRole("dialog");
    fireEvent.change(within(drawer).getByLabelText("Org ID"), { target: { value: "ORG-HQ-01" } });
    fireEvent.click(within(drawer).getByRole("button", { name: "Create" }));
    expect(await within(drawer).findByText("Org ID ORG-HQ-01 already exists")).toBeDefined();
    expect(screen.queryByText(CONFLICT_MESSAGE)).toBeNull();
  });

  test("t04 a 409 that is not a version conflict shows its own reason", () => {
    render(
      <ApiErrorState
        error={{
          statusCode: 409,
          problem: {
            code: "PROJECT_ARCHIVED",
            title: "This project is archived and read-only",
            detail: "Unarchive it to change its masters.",
          },
        }}
        onReload={() => {}}
      />,
    );
    expect(screen.getByText("This project is archived and read-only")).toBeDefined();
    expect(screen.queryByText(CONFLICT_MESSAGE)).toBeNull();
  });

  test("t04 a version conflict keeps the 'someone else changed this' prompt", () => {
    render(
      <ApiErrorState
        error={{ statusCode: 409, problem: { code: "VERSION_CONFLICT" } }}
        onReload={() => {}}
      />,
    );
    expect(screen.getByText(CONFLICT_MESSAGE)).toBeDefined();
    expect(screen.getByRole("button", { name: "Reload" })).toBeDefined();
  });
});
