import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { admit, resetAdmitCache } from "./admit";

const reply = (status: number) => vi.fn(async () => new Response(null, { status }));
const input = { accessToken: "tok", appLease: undefined, context: undefined };

beforeEach(() => resetAdmitCache());
afterEach(() => vi.restoreAllMocks());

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
  it("NEVER serves a past answer: a revoke is seen by the very next ask (no result cache)", async () => {
    const ok = reply(200);
    expect(await admit(input, "http://api", ok as never, 1000)).toBe("ok");
    const revoked = reply(401);
    expect(await admit(input, "http://api", revoked as never, 1001)).toBe("revoked"); // 1 ms later, not 5 s
    expect(revoked).toHaveBeenCalledTimes(1);
  });

  it("concurrent asks for the same session share ONE call, and the answer is not kept afterwards", async () => {
    // Deduplication is under test here; deterministic hashing keeps scheduling independent of the crypto thread pool.
    vi.spyOn(crypto.subtle, "digest").mockResolvedValue(new ArrayBuffer(32));
    let release: (r: Response) => void = () => undefined;
    const slow = vi.fn(
      () =>
        new Promise<Response>((resolve) => {
          release = resolve;
        }),
    );
    const first = admit(input, "http://api", slow as never, 1);
    const second = admit(input, "http://api", slow as never, 1);
    await vi.waitFor(() => expect(slow).toHaveBeenCalledTimes(1));
    release(new Response("{}", { status: 200 }));
    expect(await Promise.all([first, second])).toEqual(["ok", "ok"]);
    expect(slow).toHaveBeenCalledTimes(1);
    const next = reply(401);
    expect(await admit(input, "http://api", next as never, 2)).toBe("revoked"); // a later ask goes to the authority
  }, 20_000);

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
