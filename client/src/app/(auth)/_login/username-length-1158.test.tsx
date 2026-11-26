import { cleanup, render, screen } from "@testing-library/react";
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
