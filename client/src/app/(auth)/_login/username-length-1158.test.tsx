import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

vi.mock("../actions", () => ({ devSignIn: vi.fn(), keycloakSignIn: vi.fn() }));

import { BullmLogin } from "./bullm-login";

afterEach(cleanup);

// SEC-BUG-01 / SEC-14 (#1158): the username field is capped at 254 characters.
describe("the login card caps the username (#1158)", () => {
  test.each(["fde", "admin"] as const)("test_1158_t01_%s_field_has_maxlength_254", (portal) => {
    render(<BullmLogin portal={portal} enabled={false} keycloak />);
    expect(screen.getByLabelText("Username or email").getAttribute("maxlength")).toBe("254");
  });

  test("test_1158_t04_the_server_message_shows_without_a_support_reference", () => {
    render(<BullmLogin portal="fde" enabled={false} keycloak error="UsernameTooLong" />);
    expect(screen.getByRole("alert").textContent).toBe("Username or email is too long.");
  });
});

// DIG-10 (#1444, ADM-AUTH-14): the cap used to drop the rest silently; now the user is told.
describe("the login card says when the username was cut at the cap (DIG-10)", () => {
  const CUT = "Username or email is too long. Only the first 254 characters were kept.";
  const field = () => screen.getByLabelText("Username or email") as HTMLInputElement;
  const fill = (length: number) => {
    fireEvent.change(field(), { target: { value: "a".repeat(length) } });
    field().setSelectionRange(length, length);
  };
  const paste = (text: string) =>
    fireEvent.paste(field(), { clipboardData: { getData: () => text } });

  test.each(["fde", "admin"] as const)("dig10_t01_%s_a_paste_past_the_cap_is_flagged", (portal) => {
    render(<BullmLogin portal={portal} enabled={false} keycloak />);
    paste("a".repeat(300));
    fill(254); // what the browser keeps
    const message = screen.getByRole("alert");
    expect(message.textContent).toBe(CUT);
    expect(field().getAttribute("aria-describedby")).toContain(message.id);
  });

  test("dig10_t02_typing_one_more_character_when_full_is_flagged", () => {
    render(<BullmLogin portal="admin" enabled={false} keycloak />);
    fill(254);
    expect(screen.queryByRole("alert")).toBeNull(); // exactly at the cap: nothing was lost yet
    fireEvent.keyDown(field(), { key: "x" });
    expect(screen.getByRole("alert").textContent).toBe(CUT);
  });

  test("dig10_t03_a_paste_that_fits_and_shortcuts_say_nothing", () => {
    render(<BullmLogin portal="fde" enabled={false} keycloak />);
    fill(200);
    paste("a".repeat(54)); // lands exactly on the cap
    fireEvent.keyDown(field(), { key: "Backspace" });
    fill(254);
    fireEvent.keyDown(field(), { key: "a", ctrlKey: true }); // select all, not typing
    expect(screen.queryByRole("alert")).toBeNull();
  });

  test("dig10_t04_a_paste_over_a_selection_counts_only_what_stays", () => {
    render(<BullmLogin portal="fde" enabled={false} keycloak />);
    fill(254);
    field().setSelectionRange(0, 254); // everything selected: the paste replaces it
    paste("a".repeat(254));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  test("dig10_t05_the_message_goes_once_the_text_is_under_the_cap_again", () => {
    render(<BullmLogin portal="admin" enabled={false} keycloak />);
    paste("a".repeat(400));
    fill(254);
    expect(screen.getByRole("alert")).toBeDefined();
    fill(253);
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
