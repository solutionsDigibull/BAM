import { beforeEach, describe, expect, it, vi } from "vitest";

import { ADMIT_TTL_MS, admit, resetAdmitCache } from "./admit";

const reply = (status: number) => vi.fn(async () => new Response(null, { status }));
const input = { accessToken: "tok", appLease: undefined, context: undefined };

beforeEach(() => resetAdmitCache());

describe("server-side admit of the BFF session", () => {
  it("200 is ok, 401 is revoked, 5xx and network errors are unavailable and never cached as ok", async () => {
    expect(await admit(input, "http://api", reply(200) as never, 1)).toBe("ok");
    resetAdmitCache();
    expect(await admit(input, "http://api", reply(401) as never, 1)).toBe("revoked");
    resetAdmitCache();
    expect(await admit(input, "http://api", reply(503) as never, 1)).toBe("unavailable");
    const boom = vi.fn(async () => {
      throw new Error("down");
    });
    expect(await admit(input, "http://api", boom as never, 2)).toBe("unavailable");
  });
  it("is cached briefly per session, then asks the authority again (a revoke is seen within the TTL)", async () => {
    const f = reply(200);
    await admit(input, "http://api", f as never, 1000);
    await admit(input, "http://api", f as never, 1000 + ADMIT_TTL_MS - 1);
    expect(f).toHaveBeenCalledTimes(1);
    const revoked = reply(401);
    expect(await admit(input, "http://api", revoked as never, 1000 + ADMIT_TTL_MS)).toBe("revoked");
  });
  it("sends the bearer token, never in the URL, and the workspace context only as a header", async () => {
    const f = reply(200);
    await admit({ accessToken: "tok", context: "ctx" }, "http://api", f as never, 1);
    const [url, init] = f.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://api/api/v1/me");
    const h = new Headers(init.headers);
    expect(h.get("authorization")).toBe("Bearer tok");
    expect(h.get("x-bam-workspace")).toBe("ctx");
  });
});
