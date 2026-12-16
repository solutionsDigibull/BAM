import type { NextRequest } from "next/server";

import { privateResponse } from "@/lib/auth-browser-policy";
import { sameOrigin } from "@/lib/same-origin";

const unavailable = () =>
  Response.json({ detail: "Invitation acceptance is temporarily unavailable." }, { status: 503 });

async function readToken(request: NextRequest): Promise<string | null> {
  const reader = request.body?.getReader();
  if (!reader) return null;
  let size = 0;
  let text = "";
  const decoder = new TextDecoder();
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > 1024) {
        await reader.cancel();
        return null;
      }
      text += decoder.decode(value, { stream: true });
    }
    text += decoder.decode();
    const token = (JSON.parse(text) as { token?: unknown } | null)?.token;
    return typeof token === "string" && /^[A-Za-z0-9_-]{32,128}$/.test(token) ? token : null;
  } catch {
    return null;
  } finally {
    reader.releaseLock();
  }
}

/** Public, fixed-destination BFF. The single-use invitation is the credential; no portal token is forwarded. */
export async function POST(request: NextRequest) {
  if (!sameOrigin(request)) return privateResponse(new Response(null, { status: 403 }));
  const token = await readToken(request);
  if (!token) return privateResponse(new Response(null, { status: 404 }));
  try {
    const response = await fetch(
      `${process.env.SBAM_API_URL ?? "http://localhost:8000"}/api/v1/invitations/accept`,
      {
        method: "POST",
        headers: { "content-type": "application/json", accept: "application/json" },
        body: JSON.stringify({ token }),
        cache: "no-store",
        redirect: "manual",
      },
    );
    // The UI needs only the accepted state. Never expose a credential-setup URL without a trusted-origin contract.
    if (response.ok) return privateResponse(Response.json({ state: "ACCEPTED" }));
    const status = response.status === 404 ? 404 : response.status === 429 ? 429 : 503;
    const headers = new Headers();
    const retry = response.headers.get("retry-after");
    if (retry && /^\d{1,6}$/.test(retry)) headers.set("retry-after", retry);
    return privateResponse(
      Response.json(
        {
          detail:
            status === 404
              ? "This invitation cannot be used."
              : status === 429
                ? "Too many attempts. Try again later."
                : "Invitation acceptance is temporarily unavailable.",
        },
        { status, headers },
      ),
    );
  } catch {
    return privateResponse(unavailable());
  }
}
