import type { NextRequest } from "next/server";

import {
  APP_LEASE_HEADER,
  APP_LEASE_SIG_HEADER,
  APP_LEASE_TS_HEADER,
  isAppLease,
  signAppLease,
} from "./app-lease";
import { CONTEXT_HEADER, cookieName } from "./tenant-workspace";

export type ApiSessionRequest = NextRequest & {
  auth?: { accessToken?: string; appLease?: string } | null;
};

/** Server-only request credentials shared by JSON and streaming downloads; never trust browser credential headers. */
export async function apiSessionHeaders(
  request: ApiSessionRequest,
  path: string,
): Promise<Headers> {
  const token = request.auth?.accessToken;
  if (typeof token !== "string") throw new Error("An API session is required.");
  const headers = new Headers({ authorization: `Bearer ${token}` });
  const lease = request.auth?.appLease;
  if (isAppLease(lease)) {
    headers.set(APP_LEASE_HEADER, lease);
    const key = process.env.BFF_ATTESTATION_KEY;
    if (key) {
      const proof = await signAppLease(key, lease, request.method, path.split("?")[0]!);
      headers.set(APP_LEASE_TS_HEADER, proof.ts);
      headers.set(APP_LEASE_SIG_HEADER, proof.sig);
    }
  }
  const context = request.cookies.get(
    cookieName((process.env.AUTH_URL ?? "").startsWith("https://")),
  )?.value;
  if (context) headers.set(CONTEXT_HEADER, context);
  return headers;
}
