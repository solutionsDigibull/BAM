import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

import { fakeApi, renderWithRefine } from "../projects/test-harness";
import { RuleDrawer } from "./rule-drawer";
import { LAYOUT } from "./test-fixtures";

afterEach(() => vi.unstubAllGlobals());

const descriptionColumn = {
  ...LAYOUT.types[1]!.columns[0]!,
  header: "Rule / Type / Description",
  field: "rule_type_description",
};
const rules = { ...LAYOUT.types[1]!, columns: [descriptionColumn] };

describe("rule drawer: the description is required (DIG-9)", () => {
  test.each([
    ["", "empty"],
    ["   ", "only spaces"],
  ])("a %j description is refused inline and nothing is sent (%s)", async (text) => {
    const api = fakeApi({});
    renderWithRefine(<RuleDrawer info={rules} onClose={() => {}} onSaved={() => {}} />);
    const field = screen.getByLabelText(descriptionColumn.header);
    fireEvent.change(field, { target: { value: text } });
    fireEvent.click(screen.getByRole("button", { name: "Create" }));
    await waitFor(() =>
      expect(screen.getByText(`${descriptionColumn.header} is required`)).toBeTruthy(),
    );
    expect(api.calls.filter((c) => c.method === "POST")).toEqual([]);
  });
});
