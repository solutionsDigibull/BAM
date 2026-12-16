"use client";

// [E16.3] Hides/disables UI entry points for operations this deployment doesn't offer yet
// (`core/features.py`, `GET /features`). Reads are never gated, only the actions that start work.
// Fetched once per session/app load (react-query dedupes concurrent callers onto one request); a
// feature re-enabled on the backend is live again on the next page load/session refresh, no client
// rebuild needed.
//
// Plain react-query over the Refine data provider's `custom`, not Refine's `useCustom`, on purpose:
// this is a courtesy check, and a failing one (even a 401) must never reach Refine's global
// auth-error handler (which `useCustom` dispatches to), because that signs the user out and
// bounces the page to /login. Going through the data provider keeps every caller on the one data
// path: the app's HTTP provider, or the workbench's adapter (`workbench/api/adapter.ts`).
import { useDataProvider } from "@refinedev/core";
import { useQuery } from "@tanstack/react-query";

import type { ApiError } from "@/providers/data-provider";

export const FEATURES_PATH = "features";

// The same 6 names `FEATURES` in core/features.py keys on. Kept here, not duplicated per call site:
// every caller imports `FeatureName`, so the known names exist in exactly one place in the client.
export const FEATURE_NAMES = [
  "ingestion",
  "knowledge",
  "sow",
  "breakdown",
  "build",
  "export",
] as const;
export type FeatureName = (typeof FEATURE_NAMES)[number];

interface FeaturesResponse {
  disabled: string[];
}

export interface FeatureGate {
  /** True only once `GET /features` has confirmed this name is disabled. Loading or a failed fetch
   * never reports `true`: the backend stays authoritative, and a courtesy check that can't load
   * must not block the action it was only trying to pre-empt (FGU-T05). */
  disabled: boolean;
  loading: boolean;
}

/** Whether `feature` is one this deployment doesn't offer yet. */
export function useFeatureGate(feature: FeatureName): FeatureGate {
  const getProvider = useDataProvider();
  const result = useQuery<FeaturesResponse, ApiError>({
    queryKey: ["feature-gate", FEATURES_PATH],
    queryFn: async () => {
      const provider = getProvider();
      if (!provider.custom) throw new Error("the data provider has no custom()");
      return (await provider.custom<FeaturesResponse>({ url: FEATURES_PATH, method: "get" })).data;
    },
    retry: false,
  });
  const loading = result.isLoading;
  const disabled = !loading && !result.error && Boolean(result.data?.disabled?.includes(feature));
  return { disabled, loading };
}
