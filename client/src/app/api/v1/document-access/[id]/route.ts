// Signed access to an uploaded document (#895, A-04). The API answers `GET .../documents/<id>/access` with a
// short-lived link to `/api/v1/document-access/<id>?t=&p=&exp=&sig=`. The link is bound to the issuing account
// and session; this handler attaches that session's access token (see `lib/signed-download.ts`) and the API
// also re-checks that the document is still released (409 when deleted or blocked since).
import type { NextRequest } from "next/server";

import { forwardDownload, problem, withSession } from "@/lib/signed-download";
import { signedDocumentUpstream } from "@/lib/proxy-path";

const FORWARD_RESPONSE = [
  "cache-control", // no-store on downloads of tenant data
  "content-disposition", // always an attachment
  "content-length",
  "content-security-policy", // sandbox: the file never renders in this origin
  "content-type",
  "cross-origin-resource-policy",
  "retry-after",
  "x-content-type-options",
  "x-correlation-id",
];

type Ctx = { params: Promise<{ id: string }> };

const handle = withSession<Ctx>(async (req, ctx) => {
  const path = signedDocumentUpstream((await ctx.params).id, req.nextUrl.searchParams);
  if (!path) return problem(400, "Bad Request", "Not a signed document link.");
  return forwardDownload(req, path, FORWARD_RESPONSE);
});

export async function GET(req: NextRequest, ctx: Ctx) {
  return handle(req, ctx);
}
