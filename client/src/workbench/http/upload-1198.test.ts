// #1198 (BUG-07): a 4xx from the server is a refusal with the server's reason, never an interrupted upload.
import { beforeEach, describe, expect, test, vi } from "vitest";

const postJson = vi.hoisted(() => vi.fn());
vi.mock("./http", async (importOriginal) => ({ ...(await importOriginal<typeof import("./http")>()), postJson }));

import { ApiFailure } from "./http";
import { UploadRefused, tusFailure, uploadOne } from "./upload";

const file = { name: "extra.md", size: 3, type: "text/markdown", data: new Blob(["abc"]) };
const failureOf = (p: Promise<unknown>) => p.then(() => { throw new Error("expected a failure"); }, (e: unknown) => e as Error);
const tusError = (status: number, body: string) => ({ originalResponse: { getStatus: () => status, getBody: () => body } });

beforeEach(() => {
  postJson.mockReset();
});

describe("#1198 upload refusals", () => {
  test("test_1198_t01_a_409_file_limit_from_post_uploads_is_a_refusal_with_the_server_reason", async () => {
    postJson.mockRejectedValue(new ApiFailure("Too many files", 409, { code: "FILE_LIMIT_REACHED", detail: "A project can hold at most 20 active files." }));
    const e = await failureOf(uploadOne("p1", file, () => {}));
    expect(e).toBeInstanceOf(UploadRefused);
    expect(e.name).toBe("UploadRefused");
    expect(e.message).toBe("This project already has 20 files");
  });

  test("test_1198_t02_a_network_drop_or_a_5xx_is_not_a_refusal", async () => {
    postJson.mockRejectedValue(new ApiFailure("Failed to fetch", 0));
    expect(await failureOf(uploadOne("p1", file, () => {}))).not.toBeInstanceOf(UploadRefused);
    postJson.mockRejectedValue(new ApiFailure("Bad gateway", 502, { detail: "Bad gateway" }));
    expect(await failureOf(uploadOne("p1", file, () => {}))).not.toBeInstanceOf(UploadRefused);
    expect(tusFailure(new Error("socket hang up"))).not.toBeInstanceOf(UploadRefused);
    expect(tusFailure(tusError(500, "oops"))).not.toBeInstanceOf(UploadRefused);
  });

  test("test_1198_t03_a_4xx_from_the_tus_hook_is_a_refusal_with_the_server_reason", () => {
    const e = tusFailure(tusError(409, JSON.stringify({ code: "FILE_LIMIT_REACHED", detail: "A project can hold at most 20 active files." })));
    expect(e).toBeInstanceOf(UploadRefused);
    expect(e.message).toBe("This project already has 20 files");
  });
});
