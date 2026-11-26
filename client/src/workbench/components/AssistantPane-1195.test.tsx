import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render as rtlRender, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import type { Snapshot } from "../api/types";

// A browser that supports dictation and already denies the microphone. Set before the modules load: dictation.ts
// reads the permission and AssistantPane creates the dictation adapter at import time.
const mic = vi.hoisted(() => {
  const permission: { state: PermissionState; onchange: null | (() => void) } = { state: "denied", onchange: null };
  class FakeRecognition {
    lang = "";
    continuous = false;
    interimResults = false;
    onstart: unknown = null;
    onend: unknown = null;
    onresult: unknown = null;
    onerror: unknown = null;
    onspeechstart: unknown = null;
    onspeechend: unknown = null;
    addEventListener() {}
    removeEventListener() {}
    start() {}
    stop() {}
    abort() {}
  }
  Object.assign(window, { SpeechRecognition: FakeRecognition, webkitSpeechRecognition: FakeRecognition });
  Object.defineProperty(navigator, "permissions", {
    configurable: true,
    value: { query: () => Promise.resolve(permission) },
  });
  Object.defineProperty(navigator, "mediaDevices", {
    configurable: true,
    value: { getUserMedia: () => Promise.reject(new DOMException("Permission denied", "NotAllowedError")) },
  });
  return { permission };
});

// The Orb draws with WebGL, which jsdom does not have.
vi.mock("./reactbits/Orb", () => ({ default: () => null }));
vi.stubGlobal(
  "ResizeObserver",
  class {
    observe() {}
    unobserve() {}
    disconnect() {}
  },
);

import { resetGoal, skipGoal } from "../lib/goal";
import { installGoalApi } from "../lib/goal.fake";
import { AssistantPane } from "./AssistantPane";

const render = (ui: React.ReactElement) =>
  rtlRender(<QueryClientProvider client={new QueryClient()}>{ui}</QueryClientProvider>);
const snap = { uploads: [], sowGeneration: [], persist: {}, steps: [], testHistory: [], versions: [], scanEvents: [] } as unknown as Snapshot;
const BLOCKED = "Microphone blocked - allow access to dictate";

let n = 0;
beforeEach(() => {
  window.history.pushState(null, "", `/projects/mic${++n}/workbench`);
  localStorage.clear();
  installGoalApi();
  resetGoal();
  skipGoal();
});
afterEach(cleanup);

// The dictation state is one store for the page, so these run in order: untouched, pressed, then granted.
describe("BUG-13: the microphone note appears only after Dictate is pressed (#1195)", () => {
  test("test_1195_t01_a_denied_microphone_shows_nothing_before_dictate", async () => {
    render(<AssistantPane snap={snap} screenId="1.1" />);
    await act(async () => {}); // the permission query has answered
    expect(screen.getByRole("button", { name: "Dictate" })).toBeTruthy();
    expect(screen.queryByText(BLOCKED)).toBeNull();
  });

  test("test_1195_t02_pressing_dictate_with_a_denied_microphone_shows_the_note", async () => {
    render(<AssistantPane snap={snap} screenId="1.1" />);
    fireEvent.click(screen.getByRole("button", { name: "Dictate" }));
    await waitFor(() => expect(screen.getByText(BLOCKED)).toBeTruthy());
    expect(screen.getByRole("button", { name: "Dictate" }).getAttribute("aria-describedby")).toBe("as-dict-note");
  });

  test("test_1195_t03_granting_the_microphone_clears_the_note", async () => {
    render(<AssistantPane snap={snap} screenId="1.1" />);
    expect(screen.getByText(BLOCKED)).toBeTruthy(); // still shown from the press above
    act(() => {
      mic.permission.state = "granted";
      mic.permission.onchange?.();
    });
    expect(screen.queryByText(BLOCKED)).toBeNull();
  });
});
