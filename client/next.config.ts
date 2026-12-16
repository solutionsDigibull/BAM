import type { NextConfig } from "next";

// The script-src policy needs a per-request nonce, so it is set by src/proxy.ts (src/lib/csp.ts); these are static.
const SECURITY_HEADERS = [
  { key: "X-Frame-Options", value: "DENY" },
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
  { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
];

// The old FDE workflow pages live in the workbench now (#716). Bookmarks and notification links to them go there.
// A workflow id that is not a UUID is not redirected: it stays a 404, as before.
// Redirects run before the proxy, which then applies its usual sign-in, role and id checks to the target.
// The ISATVON page goes to the workbench's Skills screen (the hash picks the screen; the browser keeps it across the redirect).
// A workflow id that is not a UUID is not redirected: the request stays a 404 (guard_t03).
const ID = "[0-9a-fA-F-]{36}";

export const WORKFLOW_PAGE_REDIRECTS = [
  // The project overview and the Documents page are the workbench's first screens now (#716).
  { source: `/projects/:projectId(${ID})`, destination: "/projects/:projectId/workbench" },
  {
    source: `/projects/:projectId(${ID})/documents`,
    destination: "/projects/:projectId/workbench#/ingestion/upload",
  },
  { source: "/projects/:projectId/workflows", destination: "/projects/:projectId/workbench" },
  {
    source: `/projects/:projectId/workflows/:workflowId(${ID})`,
    destination: "/projects/:projectId/workbench",
  },
  {
    source: `/projects/:projectId/workflows/:workflowId(${ID})/:page(build|code|manifests|certification|versions)`,
    destination: "/projects/:projectId/workbench",
  },
  {
    source: `/projects/:projectId/workflows/:workflowId(${ID})/isatvon`,
    destination: "/projects/:projectId/workbench#/workbench/skills",
  },
].map((r) => ({ ...r, permanent: false }));

const nextConfig: NextConfig = {
  output: "standalone",
  poweredByHeader: false,
  // Dev only (ignored by `next build`): browsers opened on 127.0.0.1 while the server says localhost. Without this, Next blocks the
  // dev bundle/HMR from that origin, the page never hydrates, and the sign-in form falls back to a native POST that the
  // `form-action 'self'` CSP then blocks when it redirects to Keycloak (blank /login).
  allowedDevOrigins: ["127.0.0.1"],
  // Turbopack's dev file cache makes `next dev` recompile after every request on a Docker Desktop (Windows) bind
  // mount, and every rebuild reloads the open page, so a form could not be filled in (#719). Dev only: `next build`
  // keeps its own cache setting. Webpack does not loop; this keeps Turbopack and its speed.
  experimental: {
    turbopackFileSystemCacheForDev: false,
    optimizePackageImports: [
      "@tabler/icons-react",
      "@xyflow/react",
      "ag-grid-react",
      "@tiptap/react",
    ],
  },
  redirects: async () => WORKFLOW_PAGE_REDIRECTS,
  headers: async () => [{ source: "/:path*", headers: SECURITY_HEADERS }],
};

export default nextConfig;
