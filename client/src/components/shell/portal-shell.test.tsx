import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

const push = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({
  usePathname: () => "/admin/users/42",
  useRouter: () => ({ push }),
}));
vi.mock("@/app/(auth)/actions", () => ({
  signOut: vi.fn(),
  signOutEverywhere: vi.fn(),
  switchPortal: vi.fn(),
}));
vi.mock("@/components/ui-kit", () => ({
  NotificationCenter: () => <button type="button">Notifications</button>,
}));

import { ADMIN_THEME_KEY, setAdminTheme } from "./admin-theme";
import { ADMIN_NAV } from "./nav";
import { adminTheme, PortalShell } from "./portal-shell";

const shell = (props: Partial<Parameters<typeof PortalShell>[0]> = {}) =>
  render(
    <PortalShell portal="admin" nav={ADMIN_NAV} canSwitch user="asha@tenant-a.test" {...props}>
      <p>page body</p>
    </PortalShell>,
  );

beforeEach(() => {
  window.localStorage.clear();
  act(() => setAdminTheme("light"));
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("the admin shell in the Workbench frame (#972)", () => {
  test("switching portals clears tenant-derived browser state before the authentication action", () => {
    shell();
    window.localStorage.setItem("sbam-admin-search-history-v1", "fixture");
    fireEvent.click(screen.getByRole("button", { name: "Account menu" }));
    const button = screen.getByRole("menuitem", { name: /FDE/ });
    fireEvent.submit(button.closest("form")!);
    expect(window.localStorage.getItem("sbam-admin-search-history-v1")).toBeNull();
  });
  test("mui_9_t01 top bar, NAVIGATE with 6 items and the workspace; the active item is aria-current", () => {
    const { container } = shell();
    const top = container.querySelector(".af-top") as HTMLElement;
    expect(within(top).getByRole("img", { name: "BuLLM" })).toBeTruthy();
    const crumbs = within(top).getByRole("navigation", { name: "Breadcrumb" });
    expect(crumbs.textContent).toBe("AdminUsers & Roles");
    expect(within(top).getByRole("navigation", { name: "Admin mode" })).toBeTruthy();
    expect(within(top).getByRole("button", { name: "Switch to dark mode" })).toBeTruthy();
    expect(within(top).getByRole("button", { name: "Notifications" })).toBeTruthy();
    expect(within(top).getByRole("button", { name: "Account menu" })).toBeTruthy();

    const nav = container.querySelector("#portal-nav") as HTMLElement;
    expect(within(nav).getByText("Admin workspace")).toBeTruthy();
    const links = within(nav).getAllByRole("link");
    expect(links.map((l) => l.textContent)).toEqual(ADMIN_NAV.map((i) => i.label));
    // the nested page keeps its parent active
    expect(within(nav).getByRole("link", { current: "page" }).textContent).toBe("Users & Roles");
    expect(container.querySelector("main.af-work")?.textContent).toBe("page body");
  });

  test("mui_9_t02 the antd bridge gives the Workbench primary per theme", () => {
    expect(adminTheme(false).token?.colorPrimary).toBe("#006c99");
    expect(adminTheme(true).token?.colorPrimary).toBe("#5B83F2");
    expect(adminTheme(false, "Inter").token?.fontFamily).toBe("Inter");
  });

  test("mui_9_t04 the NAVIGATE search filters the items and Enter opens the first match", () => {
    const { container } = shell();
    const nav = container.querySelector("#portal-nav") as HTMLElement;
    const search = within(nav).getByRole("searchbox", { name: "Search pages" });
    fireEvent.change(search, { target: { value: "reg" } });
    expect(
      within(nav)
        .getAllByRole("link")
        .map((l) => l.textContent),
    ).toEqual(["Registry"]);
    fireEvent.keyDown(search, { key: "Enter" });
    expect(push).toHaveBeenCalledWith("/admin/registry");
    fireEvent.change(search, { target: { value: "zzz" } });
    expect(within(nav).queryAllByRole("link")).toHaveLength(0);
    expect(within(nav).getByText(/No page matches/)).toBeTruthy();
  });

  test("1126 t01: Enter while composing does not navigate/submit", () => {
    const { container } = shell();
    const search = within(container.querySelector("#portal-nav") as HTMLElement).getByRole(
      "searchbox",
      { name: "Search pages" },
    );
    fireEvent.change(search, { target: { value: "reg" } });
    push.mockClear();
    fireEvent.keyDown(search, { key: "Enter", isComposing: true });
    fireEvent.keyDown(search, { key: "Enter", keyCode: 229 });
    expect(push).not.toHaveBeenCalled();
  });

  test("1126 t02: plain Enter still selects the first item", () => {
    const { container } = shell();
    const search = within(container.querySelector("#portal-nav") as HTMLElement).getByRole(
      "searchbox",
      { name: "Search pages" },
    );
    fireEvent.change(search, { target: { value: "reg" } });
    push.mockClear();
    fireEvent.keyDown(search, { key: "Enter" });
    expect(push).toHaveBeenCalledWith("/admin/registry");
  });

  test("mui_9_t02 theme toggle switches data-theme on .bam-admin, persists, survives storage that throws", () => {
    const { container } = shell();
    const root = () => container.querySelector(".bam-admin") as HTMLElement;
    expect(root().dataset.theme).toBe("light");
    fireEvent.click(screen.getByRole("button", { name: "Switch to dark mode" }));
    expect(root().dataset.theme).toBe("dark");
    expect(window.localStorage.getItem(ADMIN_THEME_KEY)).toBe("dark");
    expect(screen.getByRole("button", { name: "Switch to light mode" })).toBeTruthy();
    // portals (drawers, modals) read the tokens from <html>
    expect(document.documentElement.classList.contains("bam-admin")).toBe(true);
    expect(document.documentElement.dataset.theme).toBe("dark");

    // storage refusing reads and writes (private mode): the toggle still works, nothing throws
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("denied");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("denied");
    });
    fireEvent.click(screen.getByRole("button", { name: "Switch to light mode" }));
    expect(root().dataset.theme).toBe("light");
  });

  test("test_mui_6_t02_the_fde_portal_has_no_theme_toggle_and_stays_light", () => {
    act(() => setAdminTheme("dark"));
    const { container } = shell({
      portal: "fde",
      nav: [{ href: "/projects", label: "My projects" }],
    });
    expect(screen.queryByRole("button", { name: /Switch to (dark|light) mode/ })).toBeNull();
    expect((container.querySelector(".portal-shell") as HTMLElement).dataset.theme).toBe("light");
    expect(screen.getByText("FDE workspace")).toBeTruthy();
  });

  test("test_mui_6_t03_account_menu_shows_who_the_portal_switch_and_sign_out", () => {
    shell();
    const avatar = screen.getByRole("button", { name: "Account menu" });
    expect(avatar.textContent).toBe("A");
    expect(avatar.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(avatar);
    const menu = screen.getByRole("menu", { name: "Account" });
    expect(within(menu).getByText("Signed in as asha@tenant-a.test")).toBeTruthy();
    const items = within(menu).getAllByRole("menuitem");
    expect(items.map((i) => i.textContent)).toEqual([
      "FDE portal",
      "Sign out",
      "Sign out everywhere",
    ]);
    // #927: the switch posts the other portal to switchPortal, it is not a plain link
    const form = items[0]!.closest("form")!;
    expect((form.querySelector('input[name="portal"]') as HTMLInputElement).value).toBe("fde");
    expect(items[0]?.getAttribute("href")).toBeNull();
    expect(items[1]?.closest("form")).toBeTruthy(); // posts the signOut action
    // Escape closes it and gives the focus back to the avatar
    fireEvent.keyDown(menu, { key: "Escape" });
    expect(screen.queryByRole("menu", { name: "Account" })).toBeNull();
    expect(document.activeElement).toBe(avatar);
  });

  test("test_mui_6_t03_without_the_other_role_there_is_no_portal_switch", () => {
    shell({ canSwitch: false });
    fireEvent.click(screen.getByRole("button", { name: "Account menu" }));
    const items = within(screen.getByRole("menu", { name: "Account" })).getAllByRole("menuitem");
    expect(items.map((i) => i.textContent)).toEqual(["Sign out", "Sign out everywhere"]);
  });

  test("mui_9_t06 a labelled hamburger opens the NAVIGATE drawer (CSS shows it at 860px and below)", () => {
    const { container } = shell();
    const burger = screen.getByRole("button", { name: "Open navigation" });
    expect(burger.getAttribute("aria-controls")).toBe("portal-nav");
    expect(burger.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(burger);
    expect(screen.getByRole("button", { name: "Close navigation" })).toBeTruthy();
    const body = container.querySelector(".af-body") as HTMLElement;
    expect(body.dataset.drawer).toBe("true");
    fireEvent.click(container.querySelector(".drawer-scrim")!); // the scrim closes it
    expect(body.dataset.drawer).toBeUndefined();
  });
});

describe("the portal switch (#927) in the account menu", () => {
  test("test_927_the_fde_side_switch_posts_the_admin_portal", () => {
    shell({ portal: "fde", nav: [{ href: "/projects", label: "My projects" }] });
    fireEvent.click(screen.getByRole("button", { name: "Account menu" }));
    const form = screen.getByRole("menuitem", { name: /Admin portal/ }).closest("form")!;
    expect((form.querySelector('input[name="portal"]') as HTMLInputElement).value).toBe("admin");
  });

  test("test_927_an_admin_only_user_gets_no_switch", () => {
    shell({ canSwitch: false });
    fireEvent.click(screen.getByRole("button", { name: "Account menu" }));
    expect(screen.queryByRole("menuitem", { name: /FDE portal/ })).toBeNull();
  });
});
