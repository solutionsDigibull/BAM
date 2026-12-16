import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useEffect, useState, type ReactNode } from "react";
import { expect, test, vi } from "vitest";

const bridge = vi.hoisted(() => ({
  owner: "actor-a",
  installed: null as { projectId: string } | null,
  reads: [] as string[],
}));
vi.mock("@/providers/browser-state-scope", () => ({ useBrowserStateScope: () => bridge.owner }));
vi.mock("@/workbench/api/adapter", () => ({
  setBamApi: (next: { projectId: string } | null) => {
    bridge.installed = next;
  },
}));
vi.mock("@/workbench/http/sbamApi", () => ({
  createSbamApi: (projectId: string) => ({ projectId }),
}));
vi.mock("@/workbench/features/login/session", () => ({ setHostSession: vi.fn() }));
vi.mock("@/workbench/lib/drafts", () => ({ setDraftScope: vi.fn() }));
vi.mock("@/workbench/lib/runHistory", () => ({ setRunHistoryScope: vi.fn() }));
vi.mock("@/workbench/lib/store", () => ({ setUiPrivateScope: vi.fn() }));
vi.mock("./host-theme", () => ({ HostTheme: ({ children }: { children: ReactNode }) => children }));
vi.mock("./scope-host", () => ({ ScopeHost: () => null }));
vi.mock("./grid-host", () => ({ GridHost: () => null }));
vi.mock("next/dynamic", () => ({ default: () => ProjectEditor }));

function ProjectEditor() {
  const [draft, setDraft] = useState("");
  useEffect(() => {
    if (bridge.installed) bridge.reads.push(bridge.installed.projectId);
  }, []);
  return (
    <input
      aria-label="Workbench edit"
      value={draft}
      onChange={(event) => setDraft(event.target.value)}
    />
  );
}

import { WorkbenchClient } from "./workbench-client";

test("project navigation rebinds reads and clears editor/query descendants; an owner change clears them too", async () => {
  const signOut = vi.fn().mockResolvedValue(undefined);
  const view = render(<WorkbenchClient projectId="project-a" user="FDE" signOut={signOut} />);
  await waitFor(() => expect(bridge.reads.at(-1)).toBe("project-a"));
  fireEvent.change(screen.getByRole("textbox", { name: "Workbench edit" }), {
    target: { value: "private draft" },
  });
  view.rerender(<WorkbenchClient projectId="project-b" user="FDE" signOut={signOut} />);
  await waitFor(() => expect(bridge.reads.at(-1)).toBe("project-b"));
  expect(screen.getByRole("textbox", { name: "Workbench edit" })).toHaveProperty("value", "");
  fireEvent.change(screen.getByRole("textbox", { name: "Workbench edit" }), {
    target: { value: "second private draft" },
  });
  bridge.owner = "actor-b";
  view.rerender(<WorkbenchClient projectId="project-b" user="FDE" signOut={signOut} />);
  expect(screen.getByRole("textbox", { name: "Workbench edit" })).toHaveProperty("value", "");
});
