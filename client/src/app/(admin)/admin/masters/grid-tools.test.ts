import type { MasterTypeInfo } from "@/contracts";
import { describe, expect, test } from "vitest";

import { autoMap } from "./add-files-tools";
import {
  chips,
  EMPTY,
  FACETS,
  facetCounts,
  isHidden,
  facetValues,
  matchesFacets,
  matchesSearch,
  pushHistory,
  readHistory,
  suppressEnter,
  toCsv,
} from "./grid-tools";
import { entry, LAYOUT } from "./test-fixtures";

const rows = [
  entry({ id: "a", stable_id: "ORG-1", payload: { location: "Pune; Hosur", org_name: "Acme" } }),
  entry({ id: "b", stable_id: "ORG-2", payload: { location: "Pune", org_name: "Beta; Co" } }),
  entry({ id: "c", stable_id: "ORG-3", payload: { location: "Delhi", org_name: "=cmd()" } }),
];

describe("MUI-4 grid helpers", () => {
  test("mui4_t01 search needs every word; facets are OR inside and AND across", () => {
    expect(matchesSearch(rows[0]!, "acme pune")).toBe(true);
    expect(matchesSearch(rows[0]!, "acme delhi")).toBe(false);
    expect(rows.filter((r) => matchesFacets(r, { location: ["Hosur", "Delhi"] })).length).toBe(2);
    expect(matchesFacets(rows[0]!, { location: ["Pune"], org_name: ["Beta"] })).toBe(false);
    expect(facetValues(rows, "location")).toEqual(["Delhi", "Hosur", "Pune"]);
    expect(chips("a; b,\n c ")).toEqual(["a", "b", "c"]);
  });

  test("mui4_t01 search history keeps 12 distinct terms, newest first", () => {
    window.localStorage.clear();
    for (let i = 0; i < 15; i++) pushHistory("SKILLS", `term ${i}`);
    pushHistory("SKILLS", "term 7");
    const h = readHistory("SKILLS");
    expect(h).toHaveLength(12);
    expect(h[0]).toBe("term 7");
    expect(new Set(h).size).toBe(12);
  });

  test("mui4_t02 CSV has the header text, quotes commas and defuses formulas", () => {
    const info = {
      ...LAYOUT.types[0]!,
      columns: [{ header: "Org Name", field: "org_name", description: "" }],
    };
    const csv = toCsv(info, rows.slice(1));
    expect(csv.split("\r\n")).toEqual(["Org Name,Status", "Beta; Co,PROPOSED", "'=cmd(),PROPOSED"]);
  });

  test("mui4_t03 Enter in an open editor adds a line; Ctrl+Enter is left to the grid (B2)", () => {
    const ev = (key: string, ctrlKey = false) => ({ key, ctrlKey, metaKey: false });
    expect(suppressEnter({ editing: true, event: ev("Enter") })).toBe(true);
    expect(suppressEnter({ editing: true, event: ev("Enter", true) })).toBe(false);
    expect(suppressEnter({ editing: false, event: ev("Enter") })).toBe(false);
    expect(suppressEnter({ editing: true, event: ev("a") })).toBe(false);
  });
});

describe("BuLLM Masters facets and hidden columns (#1354)", () => {
  test("1354 facet counts per value, blank cells as (Empty) last and filterable", () => {
    const blank = { ...rows[0]!, id: "x", payload: { ...rows[0]!.payload, location: "" } };
    const all = [...rows, blank];
    expect(facetCounts(all, "location")).toEqual([
      ["Delhi", 1],
      ["Hosur", 1],
      ["Pune", 2],
      [EMPTY, 1],
    ]);
    expect(all.filter((r) => matchesFacets(r, { location: [EMPTY] }))).toEqual([blank]);
  });

  test("1354 the facets and hidden columns of each master", () => {
    expect(FACETS.ORGANIZATION!.map((f) => f.label)).toEqual([
      "Company / Type",
      "Location",
      "Certifications",
    ]);
    expect(FACETS.SKILLS!.map((f) => f.label)).toEqual(["A · Automation", "O · Outcome"]);
    expect(FACETS.TOOLING!.map((f) => f.label)).toEqual([
      "Owner/access",
      "Refresh Frequency",
      "Status",
      "Category",
    ]);
    expect(["documents", "artifacts", "location"].map((f) => isHidden("ORGANIZATION", f))).toEqual([
      true,
      true,
      false,
    ]);
    expect(
      ["category", "bullm_badge", "source_tab", "tool_name"].map((f) => isHidden("TOOLING", f)),
    ).toEqual([true, true, true, false]);
  });

  test("never writes two columns named Status when the master has its own (DIG-12)", () => {
    const info = {
      columns: [
        { field: "name", header: "Name" },
        { field: "record_status", header: "Status" },
      ],
    } as unknown as MasterTypeInfo;
    const rows = [
      { payload: { name: "Tool", record_status: "Live" }, status: "PROPOSED" },
    ] as never;
    const header = toCsv(info, rows).split("\r\n")[0]!.split(",");
    expect(header).toEqual(["Name", "Status", "Entry status"]);
    expect(new Set(header).size).toBe(header.length);
  });

  test("an exported file imports back: Status keeps its own column, Entry status is ignored (DIG-12)", () => {
    const info = {
      columns: [
        { field: "name", header: "Name" },
        { field: "record_status", header: "Status" },
      ],
    } as unknown as MasterTypeInfo;
    const rows = [
      { payload: { name: "Tool", record_status: "Live" }, status: "PROPOSED" },
    ] as never;
    const header = toCsv(info, rows).split("\r\n")[0]!.split(",");
    expect(autoMap(header, info)).toEqual({
      Name: "name",
      Status: "record_status",
      "Entry status": "",
    });
  });

  test("a master with no Status column of its own keeps the plain Status header (DIG-12)", () => {
    const info = { columns: [{ field: "name", header: "Name" }] } as unknown as MasterTypeInfo;
    const rows = [{ payload: { name: "Tool" }, status: "APPROVED" }] as never;
    expect(toCsv(info, rows).split("\r\n")[0]).toBe("Name,Status");
  });
});
