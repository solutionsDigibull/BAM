"use client";

// The Scope screen (workbench step 3.1) is the SOW screen of the FDE portal: it edits the strict TipTap document the
// backend saves (ADR 0019) and already has versions, diff, impact, citations and Approve. The workbench draws an empty
// slot in its centre pane; this renders the screen into that slot through a portal, so it keeps the app's data
// provider (the workbench nests its own) and takes on the workbench's light or dark look.
import { createPortal } from "react-dom";

import { SowScreen } from "@/app/(fde)/projects/[projectId]/sow/sow-screen";
import { citeFromSearch } from "@/lib/workbench-links";
import { useSlotElement } from "@/workbench/host/slots";
import { usePath } from "@/workbench/lib/route";

import { HostTheme } from "./host-theme";

export function ScopeHost({ projectId }: { projectId: string }) {
  const slot = useSlotElement("scope");
  usePath(); // a deep link from the Sub-Skill drawer changes the hash, so this re-reads the cite parameter
  if (!slot) return null;
  const cite = typeof window === "undefined" ? null : citeFromSearch(window.location.search);
  return createPortal(
    <HostTheme>
      <div className="scope-host-body">
        <SowScreen projectId={projectId} focusRef={cite} />
      </div>
    </HostTheme>,
    slot,
  );
}
