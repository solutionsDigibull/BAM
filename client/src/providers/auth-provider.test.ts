import { afterEach, describe, expect, it, vi } from "vitest";
const { endSession } = vi.hoisted(() => ({ endSession: vi.fn() }));
vi.mock("@/lib/session-ended", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/session-ended")>()),
  endSession,
}));

import { authProvider } from "./auth-provider";
afterEach(() => vi.clearAllMocks());

describe("authProvider (E1.14)", () => {
  it("sends ordinary expiry through session cleanup in either portal and ignores other errors", async () => {
    window.history.pushState({}, "", "/admin/projects");
    await authProvider.onError({ statusCode: 401 });
    expect(endSession).toHaveBeenCalledTimes(1);
    window.history.pushState({}, "", "/projects");
    await authProvider.onError({ statusCode: 401 });
    expect(endSession).toHaveBeenCalledTimes(2);
    expect(await authProvider.onError({ statusCode: 409 })).toEqual({});
  });

  it("keeps a fresh-assurance challenge available to the form instead of ending its session", async () => {
    expect(
      await authProvider.onError({
        statusCode: 401,
        authChallenge: 'Bearer error="insufficient_user_authentication", acr_values="2"',
      }),
    ).toEqual({});
    expect(endSession).not.toHaveBeenCalled();
  });
});
