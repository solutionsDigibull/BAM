import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

import { NEUTRAL_WHERE, NEUTRAL_WHO, parseGoal } from "../lib/goal";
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

/** The visible value of each What / Who / Where card. */
const cards = () =>
  Array.from(document.querySelectorAll(".goal-part-value")).map((e) => e.textContent);
const type = (tail: string) =>
  fireEvent.change(screen.getByLabelText("Agent goal"), { target: { value: GOAL_PREFIX + tail } });

describe("BUG-01: Who and Where use neutral wording when the goal does not name them (#1192)", () => {
  test("test_1192_t01_no_for_shows_your_team_and_your_market", () => {
    render(<GoalCapture />);
    type("quoting customer RFQs");
    expect(cards()).toEqual(["quoting customer RFQs", "your team", "your market"]);
    expect(screen.getByRole("button", { name: /^Who is not in the goal, so your team is used/ })).toBeTruthy();
  });

  test("test_1192_t02_who_named_but_no_in_shows_your_market", () => {
    render(<GoalCapture />);
    type("quoting RFQs for sales teams");
    expect(cards()).toEqual(["quoting RFQs", "sales teams", "your market"]);
  });

  test("test_1192_t03_nothing_typed_keeps_the_hints", () => {
    render(<GoalCapture />);
    expect(cards()).toEqual(["what it automates", "for who", "in where"]);
  });

  test("test_1192_t04_cards_and_parse_goal_share_the_wording", () => {
    expect(parseGoal("quoting customer RFQs")).toEqual({
      what: "quoting customer RFQs",
      who: NEUTRAL_WHO,
      where: NEUTRAL_WHERE,
    });
    expect([NEUTRAL_WHO, NEUTRAL_WHERE]).toEqual(["your team", "your market"]);
  });
});
