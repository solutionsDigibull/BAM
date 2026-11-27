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
