import { afterEach, expect, test, vi } from "vitest";

import { browserDraftKey } from "@/lib/browser-drafts";
import fixture from "../../../../../../e2e/fixtures/sow-ms01.json";
import { clearDraft, readDraft, writeDraft } from "./sow-draft";

afterEach(() => {
  vi.restoreAllMocks();
  sessionStorage.clear();
});

test("same actor can recover after reload; other actors and projects get no draft", () => {
  writeDraft("project-a", 1, fixture.content_tiptap, "owner-a");
  expect(readDraft("project-a", "owner-a")?.doc).toEqual(fixture.content_tiptap);
  expect(readDraft("project-a", "owner-b")).toBeNull();
  expect(readDraft("project-b", "owner-a")).toBeNull();
  clearDraft("project-a", "owner-b");
  expect(readDraft("project-a", "owner-a")).not.toBeNull();
  clearDraft("project-a", "owner-a");
  expect(readDraft("project-a", "owner-a")).toBeNull();
});

test("an unknown owner never stores or restores content, including unowned legacy drafts", () => {
  sessionStorage.setItem(
    "sbam.sow.draft.project-a",
    JSON.stringify({ baseVersion: 1, doc: fixture.content_tiptap }),
  );
  writeDraft("project-a", 1, fixture.content_tiptap, null);
  expect(readDraft("project-a", null)).toBeNull();
  expect(readDraft("project-a", "owner-a")).toBeNull();
  expect(sessionStorage.length).toBe(1);
});

test("malformed versions and blocked storage fail closed without breaking the editor", () => {
  sessionStorage.setItem(
    browserDraftKey("owner-a", "sow", "project-a"),
    JSON.stringify({ baseVersion: -1, doc: fixture.content_tiptap }),
  );
  expect(readDraft("project-a", "owner-a")).toBeNull();
  vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
    throw new Error("blocked");
  });
  expect(readDraft("project-a", "owner-a")).toBeNull();
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
    throw new Error("blocked");
  });
  expect(() => writeDraft("project-a", 1, fixture.content_tiptap, "owner-a")).not.toThrow();
});
