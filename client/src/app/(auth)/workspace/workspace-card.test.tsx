import { render, screen } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";

vi.mock("./workspace-picker", () => ({ WorkspacePicker: () => <div>picker body</div> }));
vi.mock("@/app/(auth)/actions", () => ({ keycloakSignIn: vi.fn() }));

import WorkspacePage from "./page";

describe("the workspace choice sits inside the login card", () => {
  test("test_login_card_hosts_the_workspace_picker", () => {
    const { container } = render(<WorkspacePage />);
    const card = container.querySelector(".login-card");
    expect(card).toBeTruthy();
    expect(card?.querySelector(".login-left")?.textContent).toContain("picker body");
    expect(screen.getByAltText(/BuLLM/)).toBeTruthy(); // the same brand frame as the sign-in
  });
});
