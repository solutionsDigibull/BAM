import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { join } from "node:path";

import { cleanup, render } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

vi.mock("../actions", () => ({ devSignIn: vi.fn(), keycloakSignIn: vi.fn() }));

import { BullmLogin } from "./bullm-login";

afterEach(cleanup);

// #1273: the login rebuild must not change what the user sees. These snapshots are the DOM of every state of both
// portals; a refactor must leave them byte-identical. Only a commit that says so on its label may update them.
const STATES = {
  keycloak: { enabled: false, keycloak: true },
  "keycloak with callback": { enabled: false, keycloak: true, callbackUrl: "/projects/x" },
  "dev sign-in only": { enabled: true, keycloak: false },
  "not configured": { enabled: false, keycloak: false },
  error: { enabled: false, keycloak: true, error: "WrongPortal" },
  "error with reference": {
    enabled: false,
    keycloak: true,
    error: "Configuration",
    reference: "ref-1234",
  },
  "unknown error": { enabled: false, keycloak: true, error: "Nope" },
} as const;

describe("the login DOM does not change (#1273)", () => {
  for (const portal of ["admin", "fde"] as const) {
    for (const [name, props] of Object.entries(STATES)) {
      test(`test_1273_dom_${portal}_${name.replaceAll(" ", "_")}`, () => {
        const { container } = render(<BullmLogin portal={portal} {...props} />);
        expect(container.innerHTML).toMatchSnapshot();
      });
    }
  }

  test("test_1273_the_login_stylesheet_is_unchanged", () => {
    const css = readFileSync(join(__dirname, "login.css"), "utf8");
    expect(createHash("sha256").update(css).digest("hex")).toMatchSnapshot();
  });
});

describe("the username input and the buttons are correct for browsers (#1273)", () => {
  test("test_1273_username_is_an_identifier_not_prose", () => {
    const { container } = render(<BullmLogin portal="fde" enabled={false} keycloak />);
    const input = container.querySelector<HTMLInputElement>("#login-username")!;
    expect(input.getAttribute("autocapitalize")).toBe("none");
    expect(input.getAttribute("autocorrect")).toBe("off");
    expect(input.getAttribute("spellcheck")).toBe("false");
    expect(input.getAttribute("enterkeyhint")).toBe("go");
    expect(input.getAttribute("autocomplete")).toBe("username");
  });

  test("test_1273_only_the_sign_in_buttons_submit_a_form", () => {
    for (const props of [
      { enabled: false, keycloak: true },
      { enabled: true, keycloak: false },
    ]) {
      const { container } = render(<BullmLogin portal="admin" {...props} />);
      for (const b of container.querySelectorAll("button")) {
        const inForm = b.closest("form") !== null;
        // inside a form: the one submit button; the carousel's controls are outside every form and say type=button
        expect(b.getAttribute("type")).toBe(inForm ? "submit" : "button");
      }
      cleanup();
    }
  });
});
