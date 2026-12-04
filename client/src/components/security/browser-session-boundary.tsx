"use client";

import { useEffect } from "react";

import { installBrowserSessionLifecycle } from "@/lib/browser-session-lifecycle";

export function BrowserSessionBoundary() {
  useEffect(() => installBrowserSessionLifecycle(window, document), []);
  return null;
}
