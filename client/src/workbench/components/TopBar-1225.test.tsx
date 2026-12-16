import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";
vi.mock("@/components/ui-kit/notification-center", () => ({ NotificationCenter: () => <button>Notifications</button> }));

import { navigate } from "../lib/route";
import { GOAL_PATH, SCREEN_ROUTES } from "../tracker/trackerConfig";
import { TopBar } from "./shell";

// #1225: the logo in the workbench top bar leads back to the FDE's project list on every screen.
const linkOn = (path: string) => {
  navigate(path, { replace: true });
  render(<TopBar syncedAt={0} offline={false} />);
  return screen.getByRole("link", { name: "Your projects" });
};

afterEach(() => cleanup());

describe("the way back to Your projects (#1225)", () => {
  test("tc20_t01 the goal screen and a later screen both link the logo to /projects", () => {
    expect(linkOn(GOAL_PATH).getAttribute("href")).toBe("/projects");
    cleanup();
    expect(linkOn(SCREEN_ROUTES["2.1"]!.path).getAttribute("href")).toBe("/projects");
  });
});
