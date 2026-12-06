import { AntdRegistry } from "@ant-design/nextjs-registry";
import type { Metadata } from "next";
import { cookies } from "next/headers";
import { connection } from "next/server";
import type { ReactNode } from "react";

import { BrowserSessionBoundary } from "@/components/security/browser-session-boundary";
import { SessionExpiryWarning } from "@/components/security/session-expiry-warning";
import { WorkspaceGuard } from "@/components/security/workspace-guard";
import { cookieName, liveContextTenant } from "@/lib/tenant-workspace";
import { AppProviders } from "@/providers/app-providers";

import "./globals.css";

export const metadata: Metadata = {
  title: { default: "SBAM", template: "%s · SBAM" },
  description: "Skills Build Acceleration Manager",
};

export default async function RootLayout({ children }: { children: ReactNode }) {
  await connection(); // render per request: the CSP nonce cannot be stamped on a prerendered page
  // The tenant workspace THIS page is rendered for: only a live server-issued context counts (a UI
  // hint for refusing stale pages; the API verifies the signed context on every request).
  const secure = (process.env.AUTH_URL ?? "").startsWith("https://");
  const tenantId = liveContextTenant((await cookies()).get(cookieName(secure))?.value);
  return (
    <html lang="en">
      <body style={{ margin: 0 }}>
        <BrowserSessionBoundary />
        <SessionExpiryWarning />
        <WorkspaceGuard tenantId={tenantId} />
        <AntdRegistry>
          <AppProviders>{children}</AppProviders>
        </AntdRegistry>
      </body>
    </html>
  );
}
