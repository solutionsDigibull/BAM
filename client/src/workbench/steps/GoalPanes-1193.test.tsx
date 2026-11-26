import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

import { GOAL_MAX } from "../lib/goal";
import { GOAL_PREFIX, GoalCapture } from "./GoalPanes";

// The send button watches its size, and jsdom has no ResizeObserver.
vi.stubGlobal(
  "ResizeObserver",
  class {
    observe() {}
    unobserve() {}
    disconnect() {}
  },
);

afterEach(cleanup);

const LIMIT = /Goal is limited to 300 characters/;
const box = () => screen.getByLabelText("Agent goal") as HTMLTextAreaElement;
const typeTo = (length: number) =>
  fireEvent.change(box(), { target: { value: GOAL_PREFIX + "x".repeat(length - GOAL_PREFIX.length) } });
const counter = () => document.getElementById("goal-count");

describe("BUG-02: the goal shows its length and says when it reaches 300 characters (#1193)", () => {
  test("test_1193_t01_counter_shows_and_follows_the_length", () => {
    render(<GoalCapture />);
    expect(counter()?.textContent).toBe(`${GOAL_PREFIX.length} / 300`);
    typeTo(120);
    expect(counter()?.textContent).toBe("120 / 300");
  });

  test("test_1193_t02_no_limit_message_under_the_limit", () => {
    render(<GoalCapture />);
    typeTo(299);
    expect(screen.queryByText(LIMIT)).toBeNull();
  });

  test("test_1193_t03_limit_message_is_announced_at_300", () => {
    render(<GoalCapture />);
    typeTo(300);
    expect(counter()?.textContent).toBe("300 / 300");
    const message = screen.getByText(LIMIT);
    expect(message.getAttribute("role")).toBe("status");
  });

  test("test_1193_t04_max_length_stays_300_and_the_box_is_described_by_the_counter", () => {
    render(<GoalCapture />);
    expect(GOAL_MAX).toBe(300);
    expect(box().maxLength).toBe(300);
    expect(box().getAttribute("aria-describedby")).toBe("goal-count");
    expect(counter()).toBeTruthy();
  });
});
