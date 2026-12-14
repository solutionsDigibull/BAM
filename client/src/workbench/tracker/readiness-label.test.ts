// The Context module's 2.4 screen is called "Readiness" in the rail (it was "Context readiness").
import { describe, expect, test } from "vitest";

import { TRACKER_ITEMS } from "./trackerConfig";

describe("Context > Readiness", () => {
  test("test_readiness_rail_label_is_readiness", () => {
    const item = TRACKER_ITEMS.find(i => i.id === "2.4");
    expect(item?.label).toBe("Readiness");
    expect(TRACKER_ITEMS.some(i => i.label === "Context readiness")).toBe(false);
  });
});
