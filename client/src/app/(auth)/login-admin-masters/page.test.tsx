import { describe, expect, test, vi } from "vitest";

vi.mock("next/navigation", () => ({
  redirect: (url: string) => {
    throw new Error(`NEXT_REDIRECT ${url}`);
  },
}));

import LegacyAdminMastersLogin from "./page";

describe("/login-admin-masters is a legacy route to the single login (#869, M8)", () => {
  test("test_mui_8_t05_lands_on_admin_masters_by_default_through_the_neutral_login", async () => {
    await expect(LegacyAdminMastersLogin({ searchParams: Promise.resolve({}) })).rejects.toThrow(
      "NEXT_REDIRECT /login?workspace=admin&callbackUrl=%2Fadmin%2Fmasters",
    );
  });

  test("test_mui_8_t05_an_explicit_callback_wins_and_an_unsafe_one_is_dropped", async () => {
    await expect(
      LegacyAdminMastersLogin({
        searchParams: Promise.resolve({ callbackUrl: "/admin/masters/tenant" }),
      }),
    ).rejects.toThrow(
      "NEXT_REDIRECT /login?workspace=admin&callbackUrl=%2Fadmin%2Fmasters%2Ftenant",
    );
    await expect(
      LegacyAdminMastersLogin({
        searchParams: Promise.resolve({ callbackUrl: "https://evil.test/" }),
      }),
    ).rejects.toThrow("NEXT_REDIRECT /login?workspace=admin");
  });
});
