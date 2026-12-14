import { isProtectedPage } from "./auth-browser-policy";

/** UX privacy guard only: authoritative authentication/authorization stays server-side. */
export function installBrowserSessionLifecycle(
  target: Window,
  document: Document,
  reload: () => void = () => target.location.reload(),
): () => void {
  let navigating = false;
  const prior = document.documentElement.style.visibility;
  const hide = () => {
    document.documentElement.style.visibility = "hidden";
  };
  const leaving = () => {
    if (isProtectedPage(target.location.pathname)) hide();
  };
  const revalidate = () => {
    navigating = true;
    hide();
    reload();
  };
  const restored = (event: PageTransitionEvent) => {
    if (event.persisted && isProtectedPage(target.location.pathname)) {
      // A full request drops frozen router/query state; it cannot renew authority from a URL.
      revalidate();
    }
  };
  // Next.js may restore its Router Cache on popstate without pagehide/pageshow.
  // A full navigation also handles query/hash history without trusting cached authorization.
  target.addEventListener("popstate", revalidate, true);
  target.addEventListener("pagehide", leaving);
  target.addEventListener("pageshow", restored);
  return () => {
    target.removeEventListener("popstate", revalidate, true);
    target.removeEventListener("pagehide", leaving);
    target.removeEventListener("pageshow", restored);
    if (!navigating) document.documentElement.style.visibility = prior;
  };
}
