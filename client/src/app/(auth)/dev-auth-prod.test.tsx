import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// #795 item 13: a production build never offers the development sign-in (the SBAM_DEV_AUTH role
// picker), whatever SBAM_DEV_AUTH says. The gate is lib/session.ts devAuthEnabled(): the login pages
// render the picker only when it is true, and the devSignIn action 404s when it is false.

const cookieSet = vi.fn();
vi.mock("server-only", () => ({}));
vi.mock("next-auth/jwt", () => ({ getToken: vi.fn() }));
vi.mock("next/headers", () => ({
  cookies: async () => ({ get: () => undefined, set: cookieSet, delete: vi.fn() }),
  headers: async () => new Headers(),
}));
vi.mock("@/auth", () => ({
  providerId: (p: string) => `keycloak-${p}`,
  signIn: vi.fn(),
  signOut: vi.fn(),
}));

const { devAuthEnabled } = await import("@/lib/session");
const { devSignIn } = await import("./actions");
const { default: LoginPage } = await import("./login/page");

const PICKER = /Development sign-in/;

async function renderPage(page: typeof LoginPage, workspace?: string) {
  render(await page({ searchParams: Promise.resolve(workspace ? { workspace } : {}) }));
}

describe("no dev sign-in picker in a production build (#795 item 13)", () => {
  beforeEach(() => {
    vi.stubEnv("KEYCLOAK_ISSUER", "");
    vi.stubEnv("AUTH_SECRET", "");
    cookieSet.mockReset();
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllEnvs();
  });

  it.each([
    ["production", "1"],
    ["production", undefined],
    ["development", undefined],
    ["development", "0"],
    ["development", "false"],
  ])("795_c_t10 NODE_ENV=%s SBAM_DEV_AUTH=%s: the gate is closed", (nodeEnv, flag) => {
    vi.stubEnv("NODE_ENV", nodeEnv);
    if (flag !== undefined) vi.stubEnv("SBAM_DEV_AUTH", flag);
    else delete process.env.SBAM_DEV_AUTH;
    expect(devAuthEnabled()).toBe(false);
  });

  it("795_c_t11 the neutral login of a production build shows no picker, whichever workspace is hinted", async () => {
    vi.stubEnv("NODE_ENV", "production");
    vi.stubEnv("SBAM_DEV_AUTH", "1"); // even when someone sets it
    for (const workspace of [undefined, "admin", "fde"]) {
      await renderPage(LoginPage, workspace);
      expect(screen.queryByText(PICKER)).toBeNull();
      cleanup();
    }
  });

  it("795_c_t12 the dev sign-in action 404s in a production build and sets no cookie", async () => {
    vi.stubEnv("NODE_ENV", "production");
    vi.stubEnv("SBAM_DEV_AUTH", "1");
    const form = new FormData();
    form.set("roles", "sbam-admin");
    await expect(devSignIn(form)).rejects.toThrow();
    expect(cookieSet).not.toHaveBeenCalled();
  });

  it("795_c_t13 control: a dev build with SBAM_DEV_AUTH=1 and no Keycloak shows the picker", async () => {
    vi.stubEnv("NODE_ENV", "development");
    vi.stubEnv("SBAM_DEV_AUTH", "1");
    expect(devAuthEnabled()).toBe(true);
    await renderPage(LoginPage);
    expect(screen.getByText(PICKER)).toBeTruthy();
  });
});
