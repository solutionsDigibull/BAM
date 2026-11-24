import { describe, expect, test } from "vitest";

import { projectNav } from "./nav";

describe("the FDE project navigation after the old screens went (#716)", () => {
  test("test_716_only_the_workbench_and_the_knowledge_explorer_are_pages_of_their_own", () => {
    expect(projectNav("/projects/p1")).toEqual([
      { href: "/projects/p1/workbench", label: "Workbench" },
      { href: "/projects/p1/knowledge", label: "Knowledge" },
    ]);
  });
});
