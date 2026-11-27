// #1217 (follow-up to BUG-10): a file from Choose folder is announced with its path in the folder, so the server keeps
// it as the document's `archive_path`; a single file is announced with its name only.
import { beforeEach, describe, expect, test, vi } from "vitest";

const postJson = vi.hoisted(() => vi.fn());
vi.mock("./http", async (importOriginal) => ({ ...(await importOriginal<typeof import("./http")>()), postJson }));

import { folderPathOf, uploadOne } from "./upload";

const NAME = "01-process-description.md";
const file = (path?: string) => ({ name: NAME, size: 3, type: "text/markdown", data: new Blob(["abc"]), path });
const announced = () => (postJson.mock.calls[0]![1] as { files: Record<string, unknown>[] }).files[0]!;

beforeEach(() => {
  postJson.mockReset();
  // Nothing accepted: uploadOne stops after the announcement, before any tus traffic.
  postJson.mockResolvedValue({ body: { token: "t", tus_endpoint: "/files/", expires_at: "", accepted: [], rejected: [{ name: NAME, code: "UNSUPPORTED_TYPE" }] } });
});

describe("#1217 folder uploads send their folder path", () => {
  test("test_1217_t06_a_folder_file_is_announced_with_its_path", async () => {
    await uploadOne("p1", file(`project/marketing/${NAME}`), () => {}).catch(() => undefined);
    expect(announced()).toEqual({ name: NAME, size: 3, mime: "text/markdown", path: `project/marketing/${NAME}` });
  });

  test("test_1217_t06_a_single_file_is_announced_without_a_path", async () => {
    await uploadOne("p1", file(), () => {}).catch(() => undefined);
    expect(announced()).toEqual({ name: NAME, size: 3, mime: "text/markdown" });
    postJson.mockClear();
    await uploadOne("p1", file(""), () => {}).catch(() => undefined);
    expect("path" in announced()).toBe(false);
  });

  test("test_1217_t06_a_path_the_server_would_refuse_is_left_out_and_the_file_still_uploads", async () => {
    const bad = [
      `/etc/${NAME}`, `../${NAME}`, `a/../${NAME}`, `./${NAME}`, `a//${NAME}`, `a${String.fromCharCode(92)}${NAME}`,
      `C:/x/${NAME}`, `a${String.fromCharCode(0)}/${NAME}`, `${"a".repeat(1100)}/${NAME}`, `a/other.md`, NAME,
    ];
    for (const p of bad) expect(folderPathOf(NAME, p)).toBeUndefined();
    await uploadOne("p1", file(`../${NAME}`), () => {}).catch(() => undefined);
    expect("path" in announced()).toBe(false);
  });
});
