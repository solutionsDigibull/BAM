// Signed downloads (#398, A-04). The API answers a download request (OKF bundle, SOW export) with a 302 to
// `/api/v1/files/<key>?exp=&sig=`, which the browser follows against this origin. The link is bound by the
// API to the account and session it was issued to, so this handler attaches the session's access token
// (see `lib/signed-download.ts`): a copied URL without that session is 401/403, never a download.
import type { NextRequest } from "next/server";

import { forwardDownload, problem, withSession } from "@/lib/signed-download";
import { signedFileUpstream } from "@/lib/proxy-path";

const FORWARD_RESPONSE = [
  "cache-control", // no-store on downloads of tenant data
  "content-disposition", // the file name of the download
  "content-length",
  "content-type",
  "etag",
  "retry-after",
  "x-correlation-id",
];

type Ctx = { params: Promise<{ key: string[] }> };

const handle = withSession<Ctx>(async (req, ctx) => {
  const path = signedFileUpstream((await ctx.params).key, req.nextUrl.searchParams);
  if (!path) return problem(400, "Bad Request", "Not a signed download link.");
  return forwardDownload(req, path, FORWARD_RESPONSE);
});

export async function GET(req: NextRequest, ctx: Ctx) {
  return handle(req, ctx);
}
