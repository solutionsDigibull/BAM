import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";
vi.mock("@/components/ui-kit/notification-center", () => ({ NotificationCenter: () => <button>Notifications</button> }));

import { type BamApi, setBamApi } from "./api/adapter";
import { ApiFailure } from "./http/http";
import { Workbench } from "./Workbench";

// #1223: a project the FDE may not open answers 404, which is not an outage.
const boot = (error: Error) => {
  setBamApi({ getSnapshot: () => Promise.reject(error) } as unknown as BamApi);
  render(<Workbench />);
};

afterEach(() => {
  cleanup();
  setBamApi(null);
});

describe("the workbench boot error (#1223)", () => {
  test("tc11_t01 a 404 on load says the project is not found, links to /projects and offers no retry", async () => {
    boot(new ApiFailure("Not found", 404));
    expect(await screen.findByText("Project not found or not available")).toBeDefined();
    // The top-bar logo (#1225) and this page's button are both links to /projects named "Your projects" on
    // purpose: same target, same accessible name (modern-web-guidance, accessibility: "Avoid inconsistent
    // link text"). Do not rename one to dodge a test; pick the button structurally (no image inside).
    const links = screen.getAllByRole("link", { name: "Your projects" });
    const own = links.filter((a) => a.querySelector("img") === null);
    expect(own).toHaveLength(1);
    expect(own[0]?.getAttribute("href")).toBe("/projects");
    expect(screen.queryByText(/Backend unreachable/)).toBeNull();
    expect(screen.queryByRole("button", { name: /Retry/ })).toBeNull();
  });

  test("tc11_t02 a network error still says the backend is unreachable and offers a retry", async () => {
    boot(new TypeError("Failed to fetch"));
    expect(await screen.findByText(/The backend did not respond \(Failed to fetch\)/)).toBeDefined();
    expect(screen.getByText(/Backend unreachable/)).toBeDefined();
    expect(screen.getByRole("button", { name: /Retry/ })).toBeDefined();
    expect(screen.queryByText("Project not found or not available")).toBeNull();
  });
});
