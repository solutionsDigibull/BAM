// #1191 (tester BUG-09, FT-40a): the Uploaded files table stays readable in the default 3-pane layout. Layout cannot
// be measured in jsdom, so these read the rules the table gets from its stylesheet.
import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, test } from "vitest";

// Run from client/ (pnpm --dir client) or from the repo root.
const file = ["src/workbench/declutter.css", "client/src/workbench/declutter.css"].map(p => resolve(process.cwd(), p)).find(existsSync)!;
const css = readFileSync(file, "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
/** Every declaration of the rules whose selector list has exactly `selector`, later rules winning. */
function rule(selector: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const m of css.matchAll(/([^{}@]+)\{([^{}]*)\}/g)) {
    if (!m[1]!.split(",").map(s => s.trim()).includes(selector)) continue;
    for (const d of m[2]!.split(";")) {
      const i = d.indexOf(":");
      if (i > 0) out[d.slice(0, i).trim()] = d.slice(i + 1).trim();
    }
  }
  return out;
}
const rem = (v: string | undefined) => (v && /^[\d.]+rem$/.test(v) ? parseFloat(v) : 0);

describe("#1191 the Uploaded files table is readable in the default layout", () => {
  test("test_1191_t01_the_table_has_a_minimum_width", () => {
    // # (2.5em) + Type (6.5rem) + Confidence (6.75rem) + actions (3em) take ~17.5rem; the rest is the File name column.
    expect(rem(rule(".bam-wb .up-table")["min-width"])).toBeGreaterThanOrEqual(28);
  });

  test("test_1191_t02_a_narrow_pane_scrolls_the_table_instead_of_clipping_it", () => {
    const wrap = rule(".bam-wb .up-table-wrap");
    expect(wrap["overflow-x"]).toBe("auto");
    expect(wrap.overflow).toBeUndefined();
  });

  test("test_1191_t03_headers_do_not_wrap", () => {
    expect(rule(".bam-wb .up-table thead th")["white-space"]).toBe("nowrap");
  });
});
