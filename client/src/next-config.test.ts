import { describe, expect, test } from "vitest";

import config from "../next.config";

describe("the dev server configuration (#719)", () => {
  test("test_719_turbopacks_dev_file_cache_is_off_because_it_reloads_the_page_in_a_loop", () => {
    expect(config.experimental?.turbopackFileSystemCacheForDev).toBe(false);
  });

  test("test_719_the_production_build_keeps_its_standalone_output_and_hidden_powered_by_header", () => {
    expect(config.output).toBe("standalone");
    expect(config.poweredByHeader).toBe(false);
  });

  test("test_716_old_workflow_pages_redirect_to_the_workbench_and_isatvon_to_its_skills_screen", async () => {
    const rules = await config.redirects!();
    const to = (path: string) => {
      const hit = rules.find((r) => {
        const re = new RegExp(
          "^" +
            r.source
              .replace(/:\w+(\([^)]*\))/g, "$1") // a named group with its own pattern
              .replace(/:\w+/g, "[^/]+") +
            "$",
        );
        return re.test(path);
      });
      return hit?.destination;
    };
    const p = "/projects/p1/workflows";
    const w = "0190f3a2-7b1c-7d4e-8f00-000000000002";
    for (const path of [
      p,
      `${p}/${w}`,
      ...["build", "code", "manifests", "certification", "versions"].map((x) => `${p}/${w}/${x}`),
    ])
      expect(to(path), path).toBe("/projects/:projectId/workbench");
    expect(to(`${p}/${w}/isatvon`)).toBe("/projects/:projectId/workbench#/workbench/skills");
    expect(to(`${p}/not-a-uuid/isatvon`)).toBeUndefined(); // stays a 404 (guard_t03)
    expect(rules.every((r) => !r.permanent)).toBe(true);
  });
});
