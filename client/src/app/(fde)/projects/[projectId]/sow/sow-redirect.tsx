"use client";

// The SOW page lives in the workbench's Scope screen (#716). The old `/sow#<feature>` anchor never reaches the server,
// so this is a client redirect: it carries the anchor over as the workbench's `cite` parameter.
import { useEffect } from "react";

import { LoadingState } from "@/components/ui-kit";
import { refFromHash, workbenchHref } from "@/lib/workbench-links";

export function SowRedirect({ projectId }: { projectId: string }) {
  useEffect(() => {
    window.location.replace(workbenchHref(projectId, "sow", refFromHash(window.location.hash)));
  }, [projectId]);
  return <LoadingState />;
}
