import { render, screen } from "@testing-library/react";
import { describe, expect, test } from "vitest";

import ContinuingPage from "./page";

// AUTH-04/AUTH-08: the second sign-in must not arrive unexplained. The page says why and its button starts the
// existing continuation (/login/continue) for the validated workspace and hint.
const show = async (query: { workspace?: string; login_hint?: string }) =>
  render(await ContinuingPage({ searchParams: Promise.resolve(query) }));

describe("the explanation before the second sign-in", () => {
  test("auth04_t07_an_admin_account_is_told_it_belongs_to_the_admin_portal_and_can_continue", async () => {
    await show({ workspace: "admin", login_hint: "admin-a" });
    expect(screen.getByRole("heading", { name: "One more step" })).toBeTruthy();
    expect(screen.getByText(/belongs to the Admin portal/)).toBeTruthy();
    expect(screen.getByText(/You may be asked to confirm your password/)).toBeTruthy();
    const go = screen.getByRole("link", { name: "Continue to the Admin portal" });
    expect(go.getAttribute("href")).toBe("/login/continue?workspace=admin&login_hint=admin-a");
    expect(screen.getByRole("link", { name: "Back to sign in" }).getAttribute("href")).toBe(
      "/login",
    );
  });

  test("auth04_t08_an_fde_account_gets_the_fde_wording_and_no_hint_when_none_is_given", async () => {
    await show({ workspace: "fde" });
    expect(screen.getByText(/belongs to the FDE portal/)).toBeTruthy();
    expect(
      screen.getByRole("link", { name: "Continue to the FDE portal" }).getAttribute("href"),
    ).toBe("/login/continue?workspace=fde");
  });

  test("auth04_t09_an_unknown_workspace_or_unfit_hint_cannot_inject_anything", async () => {
    await show({ workspace: "evil", login_hint: "a b&prompt=none" });
    const href = screen.getByRole("link", { name: /^Continue to the/ }).getAttribute("href");
    expect(href).toBe("/login/continue?workspace=fde");
  });
});
