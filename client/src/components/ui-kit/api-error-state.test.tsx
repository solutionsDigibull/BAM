import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";

import { ApiErrorState, CONFLICT_MESSAGE, LOCKED_MESSAGE, STALE_MESSAGE } from ".";

describe("ApiErrorState (E1.14)", () => {
  test("ordinary expiry offers session cleanup", () => {
    render(<ApiErrorState error={{ statusCode: 401 }} />);
    expect(screen.getByRole("link", { name: "Sign in again" }).getAttribute("href")).toBe(
      "/api/session/end",
    );
  });

  test("fresh assurance offers explicit verification with the current resource as a hint", () => {
    window.history.replaceState(null, "", "/admin/masters/tenant/rules");
    render(
      <ApiErrorState
        error={{
          statusCode: 401,
          authChallenge: 'Bearer error="insufficient_user_authentication", acr_values="2"',
        }}
      />,
    );
    const link = screen.getByRole("link", { name: "Verify sign-in" });
    const url = new URL(link.getAttribute("href")!, "http://localhost");
    expect(url.pathname).toBe("/api/session/verify");
    expect(url.searchParams.get("acr")).toBe("2");
    expect(url.searchParams.get("next")).toBe("/admin/masters/tenant/rules");
    window.history.replaceState(null, "", "/");
  });
  test("e1_14_t04 412 shows the stale-data dialog with a reload option", () => {
    const onReload = vi.fn();
    render(<ApiErrorState error={{ statusCode: 412 }} onReload={onReload} />);
    expect(screen.getByRole("dialog")).toBeDefined();
    expect(screen.getByText(STALE_MESSAGE)).toBeDefined();
    fireEvent.click(screen.getByRole("button", { name: "Reload" }));
    expect(onReload).toHaveBeenCalledOnce();
  });

  test("e1_14_t04b 412 without onReload still shows a Reload button that reloads the page", () => {
    const reload = vi.fn();
    vi.stubGlobal("location", { ...window.location, reload });
    try {
      render(<ApiErrorState error={{ statusCode: 412 }} />);
      expect(screen.getByRole("dialog")).toBeDefined();
      fireEvent.click(screen.getByRole("button", { name: "Reload" }));
      expect(reload).toHaveBeenCalledOnce();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  test("e1_14_t06 423 shows the locked banner", () => {
    render(<ApiErrorState error={{ statusCode: 423, problem: { code: "LOCKED" } }} />);
    expect(screen.getByText(LOCKED_MESSAGE)).toBeDefined();
  });

  test("e1_14_t06 409 shows the conflict reload prompt", () => {
    const onReload = vi.fn();
    render(<ApiErrorState error={{ statusCode: 409 }} onReload={onReload} />);
    expect(screen.getByText(CONFLICT_MESSAGE)).toBeDefined();
    fireEvent.click(screen.getByRole("button", { name: "Reload" }));
    expect(onReload).toHaveBeenCalledOnce();
  });

  test("e1_14_t05 422 lists the field errors", () => {
    render(<ApiErrorState error={{ statusCode: 422, errors: { name: ["required"] } }} />);
    expect(screen.getByText("name: required")).toBeDefined();
  });

  test("503 offers a retry", () => {
    const onRetry = vi.fn();
    render(<ApiErrorState error={{ statusCode: 503 }} onRetry={onRetry} />);
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(onRetry).toHaveBeenCalledOnce();
  });

  // FGU-T04 [E16.3]: a FEATURE_UNAVAILABLE 503 that reaches the client anyway (a race with the gate's
  // own GET /features, or a caller that skipped the gate) is handled by this same generic 503 case,
  // never as an unhandled error.
  test("fgu_t04 a stray FEATURE_UNAVAILABLE 503 shows the backend's own reason, with a retry", () => {
    const onRetry = vi.fn();
    render(
      <ApiErrorState
        error={{
          statusCode: 503,
          message: "sow is not available in this deployment yet",
          problem: {
            code: "FEATURE_UNAVAILABLE",
            detail: "sow is not available in this deployment yet",
          },
        }}
        onRetry={onRetry}
      />,
    );
    expect(screen.getByText("sow is not available in this deployment yet")).toBeDefined();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(onRetry).toHaveBeenCalledOnce();
  });
});
