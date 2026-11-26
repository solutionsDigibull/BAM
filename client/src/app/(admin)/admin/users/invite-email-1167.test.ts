import { describe, expect, test } from "vitest";

import { isEmail } from "./user-api";

const A_UMLAUT = String.fromCodePoint(0xe4);
const O_UMLAUT = String.fromCodePoint(0xf6);

// Admin Users SEC-BUG-01 / SEC-13 (#1167): the UI refuses internationalised addresses, like the API.
describe("invite email: the UI agrees with the API (#1167)", () => {
  test("test_1167_t03_the_ui_refuses_an_internationalised_domain_and_local_part", () => {
    expect(isEmail(`x@ex${A_UMLAUT}mple.test`)).toBe(false);
    expect(isEmail(`j${O_UMLAUT}@example.test`)).toBe(false);
    expect(isEmail("x@example.test")).toBe(true);
  });
});
