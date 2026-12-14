import { describe, expect, it, vi } from "vitest";

import { APP_LEASE_HEADER, fetchAppLease, isAppLease } from "./app-lease";

const ID = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d";
const ok = (body: unknown, status = 200) =>
  vi.fn(async () => new Response(JSON.stringify(body), { status })) as unknown as typeof fetch;

describe("app lease bootstrap", () => {
  it("accepts only a well-formed UUID from the API", async () => {
    expect(await fetchAppLease("http://api", "tok", ok({ app_lease_id: ID }))).toBe(ID);
    expect(
      await fetchAppLease("http://api", "tok", ok({ app_lease_id: "not-a-uuid" })),
    ).toBeUndefined();
    expect(await fetchAppLease("http://api", "tok", ok({}))).toBeUndefined();
    expect(await fetchAppLease("http://api", "tok", ok({ app_lease_id: ID }, 401))).toBeUndefined();
  });
  it("fails closed when the API is unreachable", async () => {
    const down = vi.fn(async () => {
      throw new Error("down");
    }) as unknown as typeof fetch;
    expect(await fetchAppLease("http://api", "tok", down)).toBeUndefined();
  });
  it("sends the signed workspace context when one is selected", async () => {
    const f = ok({ app_lease_id: ID });
    await fetchAppLease("http://api", "tok", f, "signed.ctx");
    const [, init] = (f as unknown as { mock: { calls: [string, RequestInit][] } }).mock.calls[0]!;
    expect(new Headers(init.headers).get("x-bam-workspace")).toBe("signed.ctx");
  });
  it("sends the session's own bearer token to the authority endpoint", async () => {
    const f = ok({ app_lease_id: ID });
    await fetchAppLease("http://api", "tok", f);
    const [url, init] = (f as unknown as { mock: { calls: [string, RequestInit][] } }).mock
      .calls[0]!;
    expect(url).toBe("http://api/api/v1/auth/app-lease");
    expect(init.method).toBe("POST");
    expect((init.headers as Record<string, string>).authorization).toBe("Bearer tok");
  });
  it("validates and names the header", () => {
    expect(isAppLease(ID)).toBe(true);
    expect(isAppLease(ID.toUpperCase())).toBe(false);
    expect(APP_LEASE_HEADER).toBe("x-bam-app-lease");
  });
});

import { signAppLease } from "./app-lease";

describe("BFF attestation signature", () => {
  it("matches the API HMAC (cross-checked vector)", async () => {
    const out = await signAppLease("kkkk", "L", "post", "/api/v1/x", 100);
    expect(out.ts).toBe("100");
    expect(out.sig).toBe("831822367d01f2603d8f99604ada1896c86f4737f2f1424ce868af1c5bd9c0ce");
  });
});
