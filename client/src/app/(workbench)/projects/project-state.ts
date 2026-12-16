// What a project's pipeline state means to an FDE, and what the card's button says. Plain data and functions.
import type { ProjectPipelineState } from "@/contracts";

export const EMPTY_PROJECTS = "No projects assigned — ask your Admin.";
// DIG-8: the project list itself answers 404 only when the session has no tenant, for example an FDE in two
// organisations who signed in before the portal asked Keycloak to pick one. Retrying cannot help; signing in again
// can - and is the only thing that can when workspace selection (AUTH-01) is off, since "Choose a workspace" then
// 404s too and bounces the user right back here (AUTH-02).
export const NO_TENANT =
  "We could not tell which workspace to open. Choose one of the workspaces you belong to, or sign out and sign in again.";

export type Tone = "idle" | "busy" | "review" | "done" | "failed";

const STATES: Record<ProjectPipelineState, { label: string; tone: Tone }> = {
  IDLE: { label: "Not started", tone: "idle" },
  INGESTING: { label: "Processing documents", tone: "busy" },
  KNOWLEDGE_BUILDING: { label: "Building knowledge", tone: "busy" },
  SOW_GENERATING: { label: "Generating the SOW", tone: "busy" },
  SOW_REVIEW: { label: "SOW ready for review", tone: "review" },
  SOW_APPROVED: { label: "SOW approved", tone: "done" },
  WORKFLOW_CREATED: { label: "Workflow created", tone: "done" },
  INGESTION_FAILED: { label: "Needs attention", tone: "failed" },
  KNOWLEDGE_FAILED: { label: "Needs attention", tone: "failed" },
  SOW_GENERATION_FAILED: { label: "Needs attention", tone: "failed" },
  CANCELLED: { label: "Cancelled", tone: "idle" },
};

export const stateOf = (state: ProjectPipelineState): { label: string; tone: Tone } =>
  STATES[state] ?? { label: state, tone: "idle" };

/** A project nobody has started opens on the goal screen; one in progress resumes where the work is. */
export const actionLabel = (state: ProjectPipelineState): string =>
  state === "IDLE" ? "Start" : "Resume";

/** The workbench resumes where the work is by itself: the link is the same for every state. */
export const workbenchHref = (projectId: string): string => `/projects/${projectId}/workbench`;
