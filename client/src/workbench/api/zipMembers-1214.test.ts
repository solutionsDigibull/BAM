// #1214: the browser unzips the members the FDE chose, so they upload as files of their own.
import { describe, expect, test } from "vitest";

import { makeZip } from "./zipFixture.test-util";
import { memberNames, unzip, zipChoices } from "./zipMembers";

const many = (n: number) => Array.from({ length: n }, (_, i) => ({ path: `docs/f${String(i).padStart(2, "0")}.md`, data: `# ${i}` }));

/** A zip whose members are deflated (what zip tools write), built with the browser's own CompressionStream. */
async function deflatedZip(entries: { path: string; data: string }[], name = "deflated.zip"): Promise<File> {
  const enc = new TextEncoder();
  const parts: Uint8Array[] = [], dir: Uint8Array[] = [];
  let offset = 0;
  for (const e of entries) {
    const path = enc.encode(e.path), raw = enc.encode(e.data);
    const packed = new Uint8Array(await new Response(new Response(raw).body!.pipeThrough(new CompressionStream("deflate-raw"))).arrayBuffer());
    const local = new DataView(new ArrayBuffer(30));
    local.setUint32(0, 0x04034b50, true); local.setUint16(8, 8, true);
    local.setUint32(18, packed.length, true); local.setUint32(22, raw.length, true); local.setUint16(26, path.length, true);
    const central = new DataView(new ArrayBuffer(46));
    central.setUint32(0, 0x02014b50, true); central.setUint16(10, 8, true);
    central.setUint32(20, packed.length, true); central.setUint32(24, raw.length, true); central.setUint16(28, path.length, true);
    central.setUint32(42, offset, true);
    parts.push(new Uint8Array(local.buffer), path, packed);
    dir.push(new Uint8Array(central.buffer), path);
    offset += 30 + path.length + packed.length;
  }
  const dirSize = dir.reduce((n, d) => n + d.length, 0);
  const end = new DataView(new ArrayBuffer(22));
  end.setUint32(0, 0x06054b50, true); end.setUint16(8, entries.length, true); end.setUint16(10, entries.length, true);
  end.setUint32(12, dirSize, true); end.setUint32(16, offset, true);
  return new File([...parts, ...dir, new Uint8Array(end.buffer)] as BlobPart[], name, { type: "application/zip" });
}

describe("#1214 unzip chosen members", () => {
  test("test_1214_t01_an_over_full_zip_offers_its_members_and_the_room_does_not_count_the_zip", async () => {
    const { plans, choices, room } = await zipChoices([makeZip(many(33), "export.zip")], 0);
    expect(plans).toEqual([]); // no "leave out" warning: the FDE chooses instead
    expect(choices).toHaveLength(1);
    expect(choices[0]!.offered).toHaveLength(33);
    expect(room).toBe(20); // the zip is not uploaded, so it takes no slot
    // Files already in the project and the other picked files shrink the room.
    expect((await zipChoices([makeZip(many(33)), new File(["# a"], "a.md")], 5)).room).toBe(14);
    // A zip that fits is not offered: it uploads as a zip, as before.
    expect((await zipChoices([makeZip(many(5))], 0)).choices).toEqual([]);
  });

  test("test_1214_t02_only_the_chosen_members_are_unzipped_each_as_its_own_file", async () => {
    const zip = await deflatedZip([{ path: "a/x.md", data: "# x".repeat(50) }, { path: "a/y.md", data: "# y" }, { path: "b/z.txt", data: "zed" }]);
    const files = await unzip(zip, ["a/x.md", "b/z.txt"]);
    expect(files.map(f => f.name)).toEqual(["x.md", "z.txt"]);
    expect(await files[0]!.text()).toBe("# x".repeat(50));
    expect(await files[1]!.text()).toBe("zed");
    // Stored members unzip too.
    const stored = await unzip(makeZip(many(3)), ["docs/f01.md"]);
    expect(stored.map(f => f.name)).toEqual(["f01.md"]);
    expect(await stored[0]!.text()).toBe("# 1");
  });

  test("test_1214_t02_same_name_members_from_different_folders_keep_their_folder_in_the_name", () => {
    expect(memberNames(["marketing/readme.md", "sales/README.md", "a/b.md"])).toEqual(["marketing_readme.md", "sales_README.md", "b.md"]);
  });

  test("test_1214_t04_a_zip_the_browser_cannot_unzip_keeps_the_warning_and_a_damaged_member_is_never_uploaded", async () => {
    const { plans, choices } = await zipChoices([makeZip(many(33).map(m => ({ ...m, method: 12 })), "bz.zip")], 0);
    expect(choices).toEqual([]);
    expect(plans[0]).toMatchObject({ name: "bz.zip", taken: 19 });
    await expect(unzip(makeZip(many(3).map(m => ({ ...m, method: 12 }))), ["docs/f00.md"])).rejects.toThrow("cannot be unzipped");
    await expect(unzip(makeZip(many(3)), ["docs/missing.md"])).rejects.toThrow();
  });
});
