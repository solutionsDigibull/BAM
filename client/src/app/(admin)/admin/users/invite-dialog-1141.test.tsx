import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { ConfigProvider } from "antd";
import { afterEach, describe, expect, test, vi } from "vitest";

import { fakeApi, renderWithRefine, user } from "../projects/test-harness";

import { UsersScreen } from "./users-screen";

const LIST = "GET /admin/users";
const ADMIN_A = user("0190f3a2-7b1c-7d4e-8f00-0000000000a1", "admin-A", ["sbam-admin"]);

afterEach(() => vi.unstubAllGlobals());

// Admin Users BUG-07 / TC-35 (#1141): the Invite dialog opens with focus in Email, an email field.
describe("the Invite dialog's Email field (#1141)", { timeout: 20_000 }, () => {
  const open = async () => {
    fakeApi({ [LIST]: { body: { items: [ADMIN_A] } } });
    // No motion: the dialog finishes opening at once (jsdom never ends a CSS animation), so antd runs its own
    // "focus the dialog" step and then afterOpenChange, the order a browser sees.
    renderWithRefine(
      <ConfigProvider theme={{ token: { motion: false } }}>
        <UsersScreen />
      </ConfigProvider>,
    );
    fireEvent.click((await screen.findAllByRole("button", { name: /Invite user/ }))[0]!);
    const dialog = await screen.findByRole("dialog");
    return within(dialog).getByLabelText("Email") as HTMLInputElement;
  };

  test("test_1141_t01_email_has_focus_when_the_dialog_opens", async () => {
    const email = await open();
    await waitFor(() => expect(document.activeElement).toBe(email));
  });

  test("test_1141_t02_email_is_an_email_input", async () => {
    const email = await open();
    expect(email.type).toBe("email");
    expect(email.getAttribute("autocomplete")).toBe("off"); // someone else's address: on purpose
  });
});
