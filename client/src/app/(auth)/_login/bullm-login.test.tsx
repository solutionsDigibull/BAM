import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

vi.mock("../actions", () => ({ devSignIn: vi.fn(), keycloakSignIn: vi.fn() }));

import { keycloakSignIn } from "../actions";
import { BullmLogin, ROTATE_MS } from "./bullm-login";
import { LOGIN_MESSAGES } from "./login-messages";

afterEach(cleanup);

describe("the FDE login in the BuLLM look (#719)", () => {
  test("test_719_keycloak_sign_in_asks_for_a_username_or_email_but_never_a_password", () => {
    const { container } = render(<BullmLogin portal="fde" enabled={false} keycloak />);
    expect(screen.getByRole("button", { name: "Sign in" })).toBeTruthy();
    expect(screen.getByLabelText("Username or email")).toBeTruthy();
    // the password is typed on Keycloak's own page: no field here can collect or accept one
    expect(container.querySelector('input[type="password"]')).toBeNull();
    expect(screen.queryByLabelText(/password/i)).toBeNull();
    expect(screen.getByText(/enter your password on the next secure step/i)).toBeTruthy();
  });

  test("test_719_the_form_sends_the_portal_and_the_callback_to_the_action", () => {
    const { container } = render(
      <BullmLogin portal="fde" enabled={false} keycloak callbackUrl="/projects/x" />,
    );
    expect((container.querySelector('input[name="portal"]') as HTMLInputElement).value).toBe("fde");
    expect((container.querySelector('input[name="callbackUrl"]') as HTMLInputElement).value).toBe(
      "/projects/x",
    );
  });

  test("test_719_a_username_without_an_at_sign_is_accepted_not_refused_as_a_bad_email", () => {
    const { container } = render(<BullmLogin portal="fde" enabled={false} keycloak />);
    const input = screen.getByLabelText("Username or email") as HTMLInputElement;
    fireEvent.change(input, { target: { value: "fde-a1" } });
    fireEvent.submit(screen.getByRole("button", { name: "Sign in" }).closest("form")!);
    expect(input.value).toBe("fde-a1");
    expect(input.name).toBe("username"); // the name the sign-in action reads
    expect(container.querySelector('[aria-invalid="true"]')).toBeNull();
    expect(screen.queryByText(/enter a valid/i)).toBeNull();
  });

  test("test_719_an_email_is_accepted_too", () => {
    const { container } = render(<BullmLogin portal="fde" enabled={false} keycloak />);
    const input = screen.getByLabelText("Username or email") as HTMLInputElement;
    fireEvent.change(input, { target: { value: "fde-a1@sbam.test" } });
    fireEvent.submit(screen.getByRole("button", { name: "Sign in" }).closest("form")!);
    expect(input.value).toBe("fde-a1@sbam.test");
    expect(container.querySelector('[aria-invalid="true"]')).toBeNull();
    expect(screen.queryByText(/enter a valid/i)).toBeNull();
  });

  test("test_719_an_error_shows_its_text_and_the_reference_as_separate_lines", () => {
    render(
      <BullmLogin
        portal="fde"
        enabled={false}
        keycloak
        error="Configuration"
        reference="1234-abcd"
      />,
    );
    expect(screen.getByRole("alert").textContent).toContain(
      "Sign-in is unavailable, try again later.",
    );
    expect(screen.getByText("Reference: 1234-abcd")).toBeTruthy();
  });

  test("test_719_the_wrong_portal_and_no_role_errors_keep_their_wording", () => {
    const { rerender } = render(
      <BullmLogin portal="fde" enabled={false} keycloak error="WrongPortal" />,
    );
    expect(screen.getByText(/This account is not authorised for the selected sign-in/)).toBeTruthy();
    rerender(<BullmLogin portal="fde" enabled={false} keycloak error="NoRole" />);
    expect(screen.getByText(/has no SBAM role/)).toBeTruthy();
  });

  test("test_719_the_development_role_buttons_appear_only_when_keycloak_is_off", () => {
    const { rerender } = render(<BullmLogin portal="fde" enabled keycloak={false} />);
    expect(screen.getByRole("button", { name: "Sign in as FDE" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Sign in as Admin + FDE" })).toBeTruthy();
    // dev sign-in on AND Keycloak on: the shortcut would end in a 401 from the API, so it is not offered
    rerender(<BullmLogin portal="fde" enabled keycloak />);
    expect(screen.queryByRole("button", { name: "Sign in as FDE" })).toBeNull();
    expect(screen.getByRole("button", { name: "Sign in" })).toBeTruthy();
    // neither on: nothing to click, and the page says so
    rerender(<BullmLogin portal="fde" enabled={false} keycloak={false} />);
    expect(screen.queryByRole("button", { name: "Sign in as FDE" })).toBeNull();
  });

  test("test_719_with_no_sign_in_configured_the_page_says_so_instead_of_offering_one", () => {
    render(<BullmLogin portal="fde" enabled={false} keycloak={false} />);
    expect(screen.getByText("Keycloak sign-in is not configured yet.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /sign in/i })).toBeNull();
  });

  test("test_719_the_panel_describes_only_what_sbam_does_today", () => {
    render(<BullmLogin portal="fde" enabled={false} keycloak />);
    expect(document.body.textContent).not.toMatch(/staging|deploy/i);
  });
});

describe("the Admin login uses the same BuLLM login (#785)", () => {
  test("test_mui_6_t05_admin_posts_portal_admin_and_the_callback_to_keycloak_sign_in", () => {
    const { container } = render(
      <BullmLogin portal="admin" enabled={false} keycloak callbackUrl="/admin/masters" />,
    );
    expect(screen.getByRole("button", { name: "Sign in" })).toBeTruthy();
    expect((container.querySelector('input[name="portal"]') as HTMLInputElement).value).toBe(
      "admin",
    );
    expect((container.querySelector('input[name="callbackUrl"]') as HTMLInputElement).value).toBe(
      "/admin/masters",
    );
    expect(screen.getByRole("link", { name: "FDE? Use the FDE login" }).getAttribute("href")).toBe(
      "/login-fde",
    );
  });

  test("test_mui_6_t06_admin_development_choices_are_admin_and_super_admin", () => {
    const { container } = render(<BullmLogin portal="admin" enabled keycloak={false} />);
    expect(screen.getByRole("button", { name: "Sign in as Admin" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Sign in as Super-admin" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Sign in as FDE" })).toBeNull();
    const roles = [...container.querySelectorAll<HTMLInputElement>('input[name="roles"]')];
    expect(roles.map((r) => r.value)).toEqual(["sbam-admin", "super-admin"]);
  });

  test("test_mui_6_t07_admin_errors_keep_their_wording_and_reference", () => {
    const { rerender } = render(
      <BullmLogin portal="admin" enabled={false} keycloak error="WrongPortal" />,
    );
    expect(screen.getByText(/This account is not authorised for the selected sign-in/)).toBeTruthy();
    rerender(<BullmLogin portal="admin" enabled={false} keycloak error="NoRole" />);
    expect(screen.getByText(/has no SBAM role/)).toBeTruthy();
    rerender(
      <BullmLogin portal="admin" enabled={false} keycloak error="Configuration" reference="r-1" />,
    );
    expect(screen.getByRole("alert").textContent).toContain(
      "Sign-in is unavailable, try again later.",
    );
    expect(screen.getByText("Reference: r-1")).toBeTruthy();
  });
});

// BUG-03 / TC-19 (#1127), WCAG 2.4.3: the sign-in comes before the carousel's controls in tab order.
describe("the sign-in form comes first in tab order (#1127)", () => {
  // Tab follows the page order when nothing has a positive tabindex.
  const tabbable = (root: HTMLElement) =>
    Array.from(
      root.querySelectorAll<HTMLElement>("a[href], button, input:not([type='hidden'])"),
    ).filter((el) => !el.hasAttribute("disabled") && el.tabIndex >= 0);

  test.each(["fde", "admin"] as const)(
    "test_1127_t01_%s_username_and_sign_in_come_before_every_carousel_control",
    (portal) => {
      const { container } = render(<BullmLogin portal={portal} enabled={false} keycloak />);
      expect(
        container.querySelector("[tabindex]:not([tabindex='0']):not([tabindex='-1'])"),
      ).toBeNull();
      const order = tabbable(container);
      const username = order.indexOf(screen.getByLabelText("Username or email"));
      const signIn = order.indexOf(screen.getByRole("button", { name: "Sign in" }));
      const panel = container.querySelector(".login-panel")!;
      const carousel = order.filter((el) => panel.contains(el)).map((el) => order.indexOf(el));
      const mode = order.indexOf(screen.getByRole("radio", { checked: true }));
      expect(mode).toBeLessThan(username); // the Admin/FDE mode (two radios), then the username, then Sign in
      expect(username).toBe(2);
      expect(signIn).toBe(3);
      expect(carousel.length).toBeGreaterThan(0); // T02: still reachable, after the form
      expect(Math.min(...carousel)).toBeGreaterThan(signIn);
    },
  );
});

// BUG-01 / TC-06 (#1109): an empty username shows an inline error and nothing is sent to Keycloak.
describe("a blank username is refused on the card (#1109)", () => {
  afterEach(() => vi.mocked(keycloakSignIn).mockClear());

  const submitForm = () =>
    fireEvent.submit(screen.getByRole("button", { name: "Sign in" }).closest("form")!);

  const submit = (portal: "fde" | "admin", value: string) => {
    render(<BullmLogin portal={portal} enabled={false} keycloak />);
    const input = screen.getByLabelText("Username or email") as HTMLInputElement;
    fireEvent.change(input, { target: { value } });
    submitForm();
    return input;
  };

  // React runs a form action in a transition: give it a tick before saying it was not called.
  const settle = () => act(() => new Promise((r) => setTimeout(r, 0)));

  test("test_1109_t01_an_empty_field_shows_the_error_and_sends_nothing", async () => {
    const input = submit("fde", "");
    await settle();
    expect(keycloakSignIn).not.toHaveBeenCalled();
    expect(screen.getByRole("alert").textContent).toBe("Username or email is required");
    expect(input.getAttribute("aria-invalid")).toBe("true");
    expect(input.getAttribute("aria-describedby")).toContain("login-username-error");
    expect(document.activeElement).toBe(input);
  });

  test("test_1109_t02_a_whitespace_only_field_is_empty_too", async () => {
    submit("fde", "   ");
    await settle();
    expect(keycloakSignIn).not.toHaveBeenCalled();
    expect(screen.getByText("Username or email is required")).toBeTruthy();
  });

  test("test_1109_t03_typing_clears_the_error_and_a_username_is_sent", async () => {
    const input = submit("fde", "");
    fireEvent.change(input, { target: { value: "fde-a1" } });
    expect(screen.queryByText("Username or email is required")).toBeNull();
    expect(input.getAttribute("aria-invalid")).toBeNull();
    submitForm();
    await waitFor(() => expect(keycloakSignIn).toHaveBeenCalledTimes(1));
    const sent = vi.mocked(keycloakSignIn).mock.calls[0]![0] as FormData;
    expect(sent.get("username")).toBe("fde-a1");
  });

  test("test_1109_t05_the_admin_portal_refuses_an_empty_field_too", async () => {
    submit("admin", "");
    await settle();
    expect(keycloakSignIn).not.toHaveBeenCalled();
    expect(screen.getByText("Username or email is required")).toBeTruthy();
  });

  test("test_1109_the_server_message_shows_without_a_support_reference", () => {
    render(<BullmLogin portal="fde" enabled={false} keycloak error="UsernameRequired" />);
    expect(screen.getByRole("alert").textContent).toBe("Username or email is required.");
  });
});

// BUG-02 / TC-17 (#1119), WCAG 2.2.2: the rotating messages can be paused, hold on hover and focus, and respect
// reduced motion.
describe("the login carousel can be paused (#1119)", () => {
  const headline = () =>
    document.querySelector(".login-quote-text.in .login-quote-head")!.textContent;
  const first = LOGIN_MESSAGES[0]!.headline;
  const second = LOGIN_MESSAGES[1]!.headline;
  const tick = (ms = ROTATE_MS) => act(() => vi.advanceTimersByTime(ms));
  const panel = () => screen.getByRole("complementary", { name: "FDE workspace highlights" });
  const view = () => render(<BullmLogin portal="fde" enabled={false} keycloak />);

  const reducedMotion = (on: boolean) => {
    window.matchMedia = vi.fn().mockImplementation((query: string) => ({
      matches: on && query.includes("reduce"),
      media: query,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })) as unknown as typeof window.matchMedia;
  };

  beforeEach(() => {
    vi.useFakeTimers();
    reducedMotion(false);
  });
  afterEach(() => {
    vi.useRealTimers();
    // @ts-expect-error jsdom has no matchMedia; the component treats its absence as "motion is fine"
    delete window.matchMedia;
  });

  test("test_1119_it_rotates_on_its_own_when_nothing_holds_it", () => {
    view();
    expect(headline()).toBe(first);
    tick();
    expect(headline()).toBe(second);
  });

  test("test_1119_t01_the_pause_button_stops_the_rotation", () => {
    view();
    fireEvent.click(screen.getByRole("button", { name: "Pause messages" }));
    fireEvent.mouseLeave(panel()); // the click came from inside the panel: leave it, it must stay paused
    tick(ROTATE_MS * 3);
    expect(headline()).toBe(first);
    expect(screen.getByRole("button", { name: "Play messages" })).toBeTruthy();
  });

  test("test_1119_t02_play_resumes_the_rotation", () => {
    view();
    fireEvent.click(screen.getByRole("button", { name: "Pause messages" }));
    fireEvent.click(screen.getByRole("button", { name: "Play messages" }));
    fireEvent.mouseLeave(panel());
    tick();
    expect(headline()).toBe(second);
    expect(screen.getByRole("button", { name: "Pause messages" })).toBeTruthy();
  });

  test("test_1119_t03_hovering_anywhere_on_the_panel_holds_it_and_leaving_resumes", () => {
    view();
    fireEvent.mouseEnter(panel());
    tick(ROTATE_MS * 2);
    expect(headline()).toBe(first);
    fireEvent.mouseLeave(panel());
    tick();
    expect(headline()).toBe(second);
  });

  test("test_1119_t04_focus_inside_the_panel_holds_it_and_focus_leaving_resumes", () => {
    view();
    const dot = screen.getByRole("button", { name: `Show message 1 of ${LOGIN_MESSAGES.length}` });
    act(() => dot.focus());
    tick(ROTATE_MS * 2);
    expect(headline()).toBe(first);
    act(() => (screen.getByLabelText("Username or email") as HTMLInputElement).focus());
    tick();
    expect(headline()).toBe(second);
  });

  test("test_1119_t05_with_reduced_motion_it_does_not_rotate_but_can_be_stepped_or_played", () => {
    reducedMotion(true);
    view();
    tick(ROTATE_MS * 3);
    expect(headline()).toBe(first);
    expect(screen.getByRole("button", { name: "Play messages" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Next message" }));
    expect(headline()).toBe(second);
    fireEvent.click(screen.getByRole("button", { name: "Play messages" }));
    fireEvent.mouseLeave(panel());
    tick();
    expect(headline()).not.toBe(second); // the user asked for motion: it rotates again
  });

  test("test_1119_t06_an_explicit_pause_is_not_undone_by_hover_or_focus_leaving", () => {
    view();
    fireEvent.mouseEnter(panel());
    fireEvent.click(screen.getByRole("button", { name: "Pause messages" }));
    fireEvent.mouseLeave(panel());
    act(() => (screen.getByLabelText("Username or email") as HTMLInputElement).focus());
    tick(ROTATE_MS * 3);
    expect(headline()).toBe(first);
  });
});
