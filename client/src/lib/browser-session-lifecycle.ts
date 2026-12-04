import { isProtectedPage } from "./auth-browser-policy";

/** UX privacy guard only: authoritative authentication/authorization stays server-side. */
export function installBrowserSessionLifecycle(
  target: Window,
  document: Document,
  reload: () => void = () => target.location.reload(),
): () => void {
  const prior = document.documentElement.style.visibility;
  const hide = () => {
    document.documentElement.style.visibility = "hidden";
  };
  const leaving = () => {
    if (isProtectedPage(target.location.pathname)) hide();
  };
  const restored = (event: PageTransitionEvent) => {
    if (event.persisted && isProtectedPage(target.location.pathname)) {
      hide();
      // A full request drops frozen router/query state; it cannot renew authority from a URL.
      reload();
    }
  };
  target.addEventListener("pagehide", leaving);
  target.addEventListener("pageshow", restored);
  return () => {
    target.removeEventListener("pagehide", leaving);
    target.removeEventListener("pageshow", restored);
    document.documentElement.style.visibility = prior;
  };
}
