import { describe, expect, test } from "vitest";

import type { SettingRow } from "@/contracts";

import {
  COLUMNS,
  changes,
  emptyText,
  matches,
  newRow,
  problems,
  validSessionTimeout,
} from "./settings-api";

const row = (id: string, cells: Partial<SettingRow> = {}): SettingRow => ({
  id,
  setting_id: "",
  setting: "",
  value: "",
  scope: "",
  owner: "",
  updated: "",
  status: "",
  ...cells,
});
const timeout = row("seed-set-05", {
  setting_id: "SET-05",
  setting: "Session timeout",
  value: "30 min",
  scope: "Security",
});
const theme = row("seed-set-07", {
  setting_id: "SET-07",
  setting: "Default theme",
  value: "System",
  scope: "UI",
});

describe("System Settings helpers (#1235)", () => {
  test("test_1235_t06_the_seven_wireframe_columns_each_have_a_field_guide", () => {
    expect(COLUMNS.map((c) => c.header)).toEqual([
      "Setting ID",
      "Setting",
      "Value",
      "Scope",
      "Owner",
      "Updated",
      "Status",
    ]);
    expect(COLUMNS.every((c) => c.description.length > 0)).toBe(true);
    expect(COLUMNS.find((c) => c.field === "updated")?.editable).toBe(false); // set by the server
  });

  test("test_1235_t06_changes_list_edits_additions_and_deletions_in_order", () => {
    const added = row("row-x", { setting: "Locale" });
    const draft = [{ ...timeout, value: "15 min", updated: "ignored" }, added];
    expect(changes([timeout, theme], draft)).toEqual([
      { row: "SET-05", col: "Value", oldV: "30 min", newV: "15 min" },
      { row: "Locale", col: "(row)", oldV: "", newV: "(added)" },
      { row: "SET-07", col: "(row)", oldV: "SET-07", newV: "(deleted)" },
    ]);
    expect(changes([timeout], [timeout])).toEqual([]);
  });

  test("test_1235_t06_search_needs_every_word_in_some_column", () => {
    expect(matches(timeout, "session 30")).toBe(true);
    expect(matches(timeout, "SECURITY")).toBe(true);
    expect(matches(timeout, "session theme")).toBe(false);
    expect(matches(timeout, "   ")).toBe(true);
  });

  test("test_1235_t06_a_new_row_is_empty_with_a_valid_unique_key", () => {
    const a = newRow();
    const b = newRow();
    expect(a.id).toMatch(/^[A-Za-z0-9_-]{1,64}$/);
    expect(a.id).not.toBe(b.id);
    expect(a.setting).toBe("");
  });

  test("test_1235_t06_the_empty_table_says_why", () => {
    expect(emptyText("abc", true)).toMatch(/^No matching settings/);
    expect(emptyText("", true)).toMatch(/Add row/);
  });

  test("test_dig42_session_timeout_must_be_minutes_or_hours", () => {
    for (const ok of ["30 min", "30min", "5 Minutes", "2 h", "24 hours", "1440 min"])
      expect(validSessionTimeout(ok), ok).toBe(true);
    for (const bad of ["abc", "", "0 min", "25 h", "1441 min", "-5 min", "1.5 h", "30"])
      expect(validSessionTimeout(bad), bad).toBe(false);
  });

  test("test_dig42_problems_flags_a_bad_session_timeout_and_nothing_else", () => {
    expect(problems([timeout, theme])).toEqual([]);
    const found = problems([
      { ...timeout, value: "abc" },
      { ...theme, value: "anything" },
    ]);
    expect(found).toHaveLength(1);
    expect(found[0]?.row).toBe("SET-05");
  });
});
