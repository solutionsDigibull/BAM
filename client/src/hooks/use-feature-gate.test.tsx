// [E16.3] FGU-T01/T02/T03/T05: the gate reads live from GET /features, never from a hardcoded list,
// and a loading or failed fetch never blocks the action it is only trying to pre-empt.
import { Refine } from "@refinedev/core";
import { renderHook, waitFor } from "@testing-library/react";
import { App } from "antd";
import type { ReactNode } from "react";
import { describe, expect, test, vi } from "vitest";

import { fakeApi, problem } from "@/app/(admin)/admin/projects/test-harness";
import { dataProvider } from "@/providers/data-provider";

import { FEATURE_NAMES, useFeatureGate } from "./use-feature-gate";

const GET = "GET /features";

// Same Refine wiring as test-harness's renderWithRefine, as a `wrapper` for renderHook (which needs
// a component, not a RenderResult).
const onAuthError = vi.fn(async () => ({}));
function withRefine({ children }: { children: ReactNode }) {
  return (
    <App>
      <Refine
        dataProvider={dataProvider}
        authProvider={{
          login: async () => ({ success: true }),
          logout: async () => ({ success: true }),
          check: async () => ({ authenticated: true }),
          onError: onAuthError,
        }}
        options={{
          disableTelemetry: true,
          reactQuery: { clientConfig: { defaultOptions: { queries: { retry: false } } } },
        }}
      >
        {children}
      </Refine>
    </App>
  );
}

describe("useFeatureGate", () => {
  test("t01: reports a feature as disabled only once GET /features lists it", async () => {
    fakeApi({ [GET]: { body: { disabled: ["sow"] } } });
    const { result } = renderHook(() => useFeatureGate("sow"), { wrapper: withRefine });
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.disabled).toBe(true);
  });

  test("t02: an unaffected feature stays available when another is disabled", async () => {
    fakeApi({ [GET]: { body: { disabled: ["sow"] } } });
    const { result } = renderHook(() => useFeatureGate("knowledge"), { wrapper: withRefine });
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.disabled).toBe(false);
  });

  test("t03: the decision is read from the live response, not a hardcoded name list", async () => {
    // If a caller ever hardcodes which names are disabled instead of reading the response, this
    // name (real per FEATURE_NAMES, but never disabled in any fixture above) would wrongly gate too.
    fakeApi({ [GET]: { body: { disabled: ["export"] } } });
    const { result } = renderHook(() => useFeatureGate("build"), { wrapper: withRefine });
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.disabled).toBe(false);
    expect(FEATURE_NAMES).toContain("build");
  });

  test("t05: while GET /features is loading, the gate never reports disabled", () => {
    fakeApi({ [GET]: { body: { disabled: ["sow"] } } });
    const { result } = renderHook(() => useFeatureGate("sow"), { wrapper: withRefine });
    expect(result.current.loading).toBe(true);
    expect(result.current.disabled).toBe(false);
  });

  test("t05: a failed GET /features fails open (never blocks the action it was gating)", async () => {
    fakeApi({ [GET]: { status: 500, body: { title: "boom" } } });
    const { result } = renderHook(() => useFeatureGate("sow"), { wrapper: withRefine });
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.disabled).toBe(false);
  });

  test("a 401 from GET /features fails open and never reaches the auth-error handler (no sign-out bounce)", async () => {
    onAuthError.mockClear();
    fakeApi({ [GET]: problem(401, "UNAUTHENTICATED") });
    const { result } = renderHook(() => useFeatureGate("sow"), { wrapper: withRefine });
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.disabled).toBe(false);
    expect(onAuthError).not.toHaveBeenCalled();
  });
});
