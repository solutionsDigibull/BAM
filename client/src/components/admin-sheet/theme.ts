// The UI team's admin grid look (BuLLM Admin wireframe, App.tsx): the same AG Grid Quartz parameters as the
// BuLLM Masters web, row and header heights, and the status-chip tones. Copied verbatim so BAM's admin tables
// look exactly like the wireframe.
import { AllCommunityModule, ModuleRegistry, themeQuartz } from "ag-grid-community";

ModuleRegistry.registerModules([AllCommunityModule]);

export const sheetLight = themeQuartz.withParams({
  accentColor: "#F2F9FD",
  backgroundColor: "#ffffff",
  headerBackgroundColor: "#F5F8FD",
  borderColor: "#DCE3EE",
  selectedRowBackgroundColor: "rgba(0,108,153,.10)",
  rowHoverColor: "rgba(15,27,45,.04)",
  fontFamily: "Inter, Arial, sans-serif",
  fontSize: 14,
  headerFontSize: 16,
  rowVerticalPaddingScale: 1.2,
});

export const sheetDark = themeQuartz.withParams({
  accentColor: "#5B83F2",
  backgroundColor: "#101E32",
  foregroundColor: "#E6EDF7",
  headerBackgroundColor: "#142540",
  borderColor: "#22395C",
  selectedRowBackgroundColor: "rgba(91,131,242,.16)",
  rowHoverColor: "rgba(91,131,242,.07)",
  fontFamily: "Inter, Arial, sans-serif",
  fontSize: 14,
  headerFontSize: 16,
  rowVerticalPaddingScale: 1.2,
});

export const ROW_HEIGHT = 64;
export const HEADER_HEIGHT = 46;

// Status cells render as pills: positive states green, paused amber, scheduled blue, everything else neutral.
const STATUS_ON = /^(active|on|connected|enabled|paid|current|passing)$/i;
const STATUS_WARN = /^(paused|invited|failing|blocked|degraded)$/i;
const STATUS_INFO = /^(scheduled|non-certifying|mock.*)$/i;
export type ChipTone = "on" | "warn" | "info" | "off";
export const chipTone = (value: string): ChipTone => {
  const v = value.trim();
  return STATUS_ON.test(v)
    ? "on"
    : STATUS_WARN.test(v)
      ? "warn"
      : STATUS_INFO.test(v)
        ? "info"
        : "off";
};

/** dd-mm-yyyy hh:mm, the wireframe's activity timestamp. */
export function stamp(at: Date | string): string {
  const t = typeof at === "string" ? new Date(at) : at;
  const p = (n: number) => String(n).padStart(2, "0");
  return `${p(t.getDate())}-${p(t.getMonth() + 1)}-${t.getFullYear()} ${p(t.getHours())}:${p(t.getMinutes())}`;
}

/** dd-mm-yyyy, the wireframe's date format. */
export const day = (at: Date | string) => stamp(at).slice(0, 10);
