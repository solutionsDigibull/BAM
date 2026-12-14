"use client";

import { useEffect, useState } from "react";

import { API_BASE, toApiError, type ApiError } from "@/providers/data-provider";

/** Read-only status: one request at a time; stop on errors, hidden tabs and unmount. */
export function useStatusRead<T>(path: string, pending?: (value: T) => boolean) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let alive = true;
    let running = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let stopped = false;
    const controller = new AbortController();
    const read = async () => {
      if (!alive || running || stopped || document.hidden) return;
      running = true;
      setBusy(true);
      try {
        const response = await fetch(`${API_BASE}${path}`, {
          signal: controller.signal,
          credentials: "same-origin",
          cache: "no-store",
          headers: { accept: "application/json" },
        });
        if (!response.ok) throw await toApiError(response);
        const value = (await response.json()) as T;
        if (!alive) return;
        setData(value);
        setError(null);
        if (pending?.(value)) timer = setTimeout(() => void read(), 2000);
        else stopped = true;
      } catch (failure) {
        if (!alive) return;
        stopped = true;
        setError(
          (failure as ApiError).statusCode
            ? (failure as ApiError)
            : { message: "Could not read the latest status. Try again.", statusCode: 0 },
        );
      } finally {
        running = false;
        if (alive) setBusy(false);
      }
    };
    const visible = () => {
      if (timer) clearTimeout(timer);
      if (!document.hidden) void read();
    };
    void read();
    document.addEventListener("visibilitychange", visible);
    return () => {
      alive = false;
      controller.abort();
      if (timer) clearTimeout(timer);
      document.removeEventListener("visibilitychange", visible);
    };
  }, [path, attempt, pending]);
  return {
    data,
    error,
    busy,
    refresh: () => {
      if (!busy) setAttempt((value) => value + 1);
    },
  };
}
