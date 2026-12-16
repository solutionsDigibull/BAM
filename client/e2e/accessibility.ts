import { mkdir, readFile, writeFile } from "node:fs/promises";
import { createRequire } from "node:module";
import { dirname } from "node:path";

import { expect, type Page, type TestInfo } from "@playwright/test";

type Finding = {
  id: string;
  impact: string | null;
  nodes: { target: unknown; failureSummary?: string }[];
};
type Report = { violations: Finding[]; incomplete: unknown[] };
type Runner = { run: (context: unknown, options: unknown) => Promise<Report> };
let source: Promise<string> | undefined;

/** Opt-in audit using the existing lint dependency. It never changes the application's CSP or dependencies. */
export async function auditPage(page: Page, info: TestInfo, state: string): Promise<void> {
  if (process.env.E2E_A11Y !== "1") return;
  source ??= (async () => {
    const resolve = createRequire(import.meta.url).resolve;
    const config = resolve("eslint-config-next");
    const plugin = resolve("eslint-plugin-jsx-a11y", { paths: [dirname(config)] });
    return readFile(resolve("axe-core/axe.min.js", { paths: [dirname(plugin)] }), "utf8");
  })();
  await page.evaluate(async () => {
    const finite = document.getAnimations().filter((animation) => {
      const end = animation.effect?.getComputedTiming().endTime;
      return typeof end === "number" && Number.isFinite(end) && end <= 2000;
    });
    await Promise.allSettled(finite.map((animation) => animation.finished));
  });
  // DevTools evaluation injects the audit engine; no nonce/CSP exception is added to the app.
  await page.evaluate(`${await source}\n;void 0;`);
  const report = await page.evaluate(async () =>
    (window as unknown as { axe: Runner }).axe.run(
      { exclude: [["nextjs-portal"]] }, // Only the development tooling overlay is outside the product audit.
      {
        runOnly: { type: "tag", values: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"] },
        resultTypes: ["violations", "incomplete"],
        elementRef: false,
      },
    ),
  );
  const path = info.outputPath(`a11y-${state}.json`);
  await mkdir(dirname(path), { recursive: true });
  await writeFile(path, JSON.stringify(report, null, 2));
  await info.attach(`a11y-${state}`, { path, contentType: "application/json" });
  console.log(
    JSON.stringify({
      a11y: state,
      test: info.title,
      violations: report.violations.map((finding) => ({
        id: finding.id,
        impact: finding.impact,
        nodes: finding.nodes.length,
        targets: finding.nodes.map((node) => node.target),
      })),
      manualReview: report.incomplete.length,
    }),
  );
  if (process.env.E2E_A11Y_STRICT === "1")
    expect(
      report.violations.map((finding) => `${finding.id}: ${finding.nodes.length}`),
      `Accessibility: ${state}`,
    ).toEqual([]);
}
