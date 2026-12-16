"use client";

import { createContext, useContext, useEffect, type ReactNode } from "react";

import { pruneBrowserDrafts } from "@/lib/browser-drafts";

const BrowserStateScope = createContext<string | null>(null);
export const useBrowserStateScope = () => useContext(BrowserStateScope);

/** Server-derived UX isolation; no credentials or session tokens enter this context. */
export function BrowserStateScopeProvider({
  scope,
  children,
}: {
  scope: string | null;
  children: ReactNode;
}) {
  useEffect(() => {
    // A sign-in page has no owner: retain same-actor recovery through expiry, but expose no drafts there.
    if (!scope) return;
    try {
      pruneBrowserDrafts(scope, window.sessionStorage);
    } catch {
      /* blocked storage */
    }
  }, [scope]);
  // Context changes must discard old editor/query state before anything can be saved under a new owner.
  return (
    <BrowserStateScope.Provider key={scope ?? "anonymous"} value={scope}>
      {children}
    </BrowserStateScope.Provider>
  );
}
