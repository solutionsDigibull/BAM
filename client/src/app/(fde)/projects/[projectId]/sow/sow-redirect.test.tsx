import { cleanup, render } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

import { SowRedirect } from "./sow-redirect";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function visit(hash: string) {
  const replace = vi.fn();
  vi.stubGlobal("location", { hash, replace });
  render(<SowRedirect projectId="p1" />);
  return replace;
}

describe("the old SOW page redirects to the workbench Scope screen (#716)", () => {
  test("test_716_the_anchor_becomes_the_cite_parameter", () => {
    expect(visit("#F-ACCESS-1")).toHaveBeenCalledWith(
      "/projects/p1/workbench?cite=F-ACCESS-1#/workbench/sow",
    );
  });

  test("test_716_an_encoded_anchor_is_decoded_once_then_encoded_for_the_query", () => {
    expect(visit("#F%20A")).toHaveBeenCalledWith(
      "/projects/p1/workbench?cite=F%20A#/workbench/sow",
    );
  });

  test("test_716_no_anchor_lands_on_the_screen", () => {
    expect(visit("")).toHaveBeenCalledWith("/projects/p1/workbench#/workbench/sow");
  });
});
