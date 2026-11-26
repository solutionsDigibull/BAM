// #1197 (BUG-06): the browser lists a zip's members and predicts what the server will take, before the upload.
import { describe, expect, test } from "vitest";

import { makeZip } from "./zipFixture.test-util";
import { zipMembers, zipPlan, zipPlans } from "./zipMembers";

const many = (n: number, ext = "md") => Array.from({ length: n }, (_, i) => ({ path: `docs/f${String(i).padStart(2, "0")}.${ext}`, data: `# ${i}` }));

describe("#1197 zip members", () => {
  test("test_1197_t01_the_reader_lists_file_members_with_sizes_and_skips_folders", async () => {
    const accent = String.fromCodePoint(0xe9);
    const zip = makeZip([{ path: "docs/" }, { path: "docs/a.md", data: "# a" }, { path: `docs/r${accent}sum${accent}.txt`, data: "hello" }]);
    expect(await zipMembers(zip)).toEqual([{ path: "docs/a.md", size: 3 }, { path: `docs/r${accent}sum${accent}.txt`, size: 5 }]);
  });

  test("test_1197_t02_a_file_that_is_not_a_readable_zip_gives_no_list", async () => {
    expect(await zipMembers(new File(["not a zip at all"], "fake.zip"))).toBeNull();
    const zip = makeZip(many(3));
    const cut = new File([await zip.slice(0, zip.size - 30).arrayBuffer(), new Uint8Array(30)], "cut.zip");
    expect(await zipMembers(cut)).toBeNull();
    expect(await zipPlans([new File(["junk"], "fake.zip")], 0)).toEqual([]); // nothing predicted, no false warning
  });

  test("test_1197_t03_33_members_in_an_empty_project_19_taken_14_left_out", async () => {
    const [plan] = await zipPlans([makeZip(many(33))], 0);
    expect(plan).toMatchObject({ name: "docs.zip", members: 33, taken: 19, room: 19 });
    expect(plan!.left).toHaveLength(14);
    expect(plan!.left[0]).toBe("docs/f19.md");
    // Unsupported members and members over 15 MB are refused anyway: they are neither taken nor counted as left out.
    const mixed = zipPlan("m.zip", [{ path: "a.md", size: 1 }, { path: "b.exe", size: 1 }, { path: "c.pdf", size: 16 * 1024 * 1024 }, { path: "d.zip", size: 1 }], 5);
    expect(mixed).toMatchObject({ members: 4, taken: 1, left: [] });
    // The archive cap (20) applies even with room to spare; files already in the project shrink the room.
    expect(zipPlan("z.zip", many(25).map(m => ({ path: m.path, size: 1 })), 50)).toMatchObject({ taken: 20 });
    const [full] = await zipPlans([makeZip(many(5))], 17);
    expect(full).toMatchObject({ taken: 2, left: ["docs/f02.md", "docs/f03.md", "docs/f04.md"] });
  });

  test("test_1197_t05_a_zip_that_fits_is_not_reported", async () => {
    expect(await zipPlans([makeZip(many(10))], 3)).toEqual([]);
    expect(await zipPlans([new File(["# a"], "a.md")], 19)).toEqual([]);
  });
});
