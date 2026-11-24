import { describe, expect, test } from "vitest";

import { citeFromSearch, refFromHash, workbenchHref } from "./workbench-links";

describe("links into the workbench (#716)", () => {
  test("test_716_a_cite_goes_in_the_query_and_the_screen_in_the_hash", () => {
    expect(workbenchHref("p1", "sow", "F-ACCESS-1")).toBe(
      "/projects/p1/workbench?cite=F-ACCESS-1#/workbench/sow",
    );
    expect(workbenchHref("p1", "skills")).toBe("/projects/p1/workbench#/workbench/skills");
  });

  test("test_716_the_old_anchor_is_decoded_and_a_bad_escape_is_dropped", () => {
    expect(refFromHash("#F%20A")).toBe("F A");
    expect(refFromHash("")).toBeNull();
    expect(refFromHash("#%E0%A4%A")).toBeNull();
  });

  test("test_716_the_cite_round_trips_through_the_query", () => {
    const href = workbenchHref("p1", "sow", "a b&c");
    expect(citeFromSearch(href.slice(href.indexOf("?"), href.indexOf("#")))).toBe("a b&c");
    expect(citeFromSearch("")).toBeNull();
  });
});
