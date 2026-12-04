import { afterEach, describe, expect, it, vi } from "vitest";

import { installBrowserSessionLifecycle } from "./browser-session-lifecycle";

const transition = (type: string, persisted: boolean) => {
  const event = new Event(type);
  Object.defineProperty(event, "persisted", { value: persisted });
  return event;
};
afterEach(() => {
  document.documentElement.style.visibility = "";
});

describe("restored authenticated documents", () => {
  it("hides before the page is frozen and keeps it hidden until a new server request", () => {
    const target = new EventTarget();
    Object.defineProperty(target, "location", { value: { pathname: "/projects/one" } });
    const reload = vi.fn();
    const cleanup = installBrowserSessionLifecycle(target as Window, document, reload);
    target.dispatchEvent(transition("pagehide", true));
    expect(document.documentElement.style.visibility).toBe("hidden");
    target.dispatchEvent(transition("pageshow", true));
    expect(reload).toHaveBeenCalledOnce();
    expect(document.documentElement.style.visibility).toBe("hidden");
    cleanup();
    expect(document.documentElement.style.visibility).toBe("hidden");
    target.dispatchEvent(transition("pageshow", true));
    expect(reload).toHaveBeenCalledOnce();
  });
  it("does not reload initial navigation or public login pages", () => {
    const target = new EventTarget();
    const location = { pathname: "/projects" };
    Object.defineProperty(target, "location", { value: location });
    const reload = vi.fn();
    const cleanup = installBrowserSessionLifecycle(target as Window, document, reload);
    target.dispatchEvent(transition("pageshow", false));
    expect(reload).not.toHaveBeenCalled();
    location.pathname = "/login-fde";
    target.dispatchEvent(transition("pagehide", true));
    target.dispatchEvent(transition("pageshow", true));
    expect(reload).not.toHaveBeenCalled();
    expect(document.documentElement.style.visibility).toBe("");
    cleanup();
  });
});

it("client router Back cannot restore a private page without a full server request", () => {
  const target = new EventTarget();
  Object.defineProperty(target, "location", { value: { pathname: "/projects/one" } });
  const reload = vi.fn();
  const cleanup = installBrowserSessionLifecycle(target as Window, document, reload);
  target.dispatchEvent(new Event("popstate"));
  expect(reload).toHaveBeenCalledOnce();
  expect(document.documentElement.style.visibility).toBe("hidden");
  cleanup();
  // A React navigation/unmount must not unhide stale data while the full reload is pending.
  expect(document.documentElement.style.visibility).toBe("hidden");
  target.dispatchEvent(new Event("popstate"));
  expect(reload).toHaveBeenCalledOnce();
});
