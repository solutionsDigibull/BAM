import { afterEach, expect, test } from "vitest";

import { browserDraftKey, pruneBrowserDrafts } from "./browser-drafts";

afterEach(() => sessionStorage.clear());

test("another actor/workspace cannot retain a prior owner's recovery data; preferences stay intact", () => {
  const own = browserDraftKey("actor-a-tenant-a", "sow", "project-1");
  const foreign = browserDraftKey("actor-b-tenant-a", "sow", "project-1");
  sessionStorage.setItem(own, "own draft");
  sessionStorage.setItem(foreign, "foreign draft");
  sessionStorage.setItem("sbam.sow.draft.project-1", "unowned legacy draft");
  sessionStorage.setItem("theme", "dark");
  pruneBrowserDrafts("actor-a-tenant-a", sessionStorage);
  expect(sessionStorage.getItem(own)).toBe("own draft");
  expect(sessionStorage.getItem(foreign)).toBeNull();
  expect(sessionStorage.getItem("sbam.sow.draft.project-1")).toBeNull();
  expect(sessionStorage.getItem("theme")).toBe("dark");
});
