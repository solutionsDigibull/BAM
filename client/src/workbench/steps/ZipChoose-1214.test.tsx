// #1214: the FDE chooses which members of an over-full zip are uploaded; only those are sent, each as its own file.
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, test } from "vitest";

import { makeZip } from "../api/zipFixture.test-util";
import { useZipLimit } from "./ZipLimit";

function Review({ files, used, onUpload }: { files: File[]; used: number; onUpload?: (files: File[]) => void }) {
  const zip = useZipLimit(files, used);
  return <>{zip.notice}
    <button disabled={zip.blocked} onClick={() => zip.send(files, out => onUpload?.(out))}>Upload</button>
    <span data-testid="extra">{zip.extra}</span>
  </>;
}
const many = (n: number) => Array.from({ length: n }, (_, i) => ({ path: `docs/f${String(i).padStart(2, "0")}.md`, data: `# ${i}` }));
const upload = () => screen.getByRole("button", { name: "Upload" }) as HTMLButtonElement;
const box = (path: string) => screen.getByRole("checkbox", { name: path }) as HTMLInputElement;
const chooser = () => screen.findByRole("region", { name: "Choose the files to upload from the zip" });

afterEach(cleanup);

describe("#1214 choose zip members", () => {
  test("test_1214_t01_33_members_in_an_empty_project_the_first_that_fit_are_preselected_and_can_be_swapped", async () => {
    render(<Review files={[makeZip(many(33), "export.zip")]} used={0} />);
    await chooser();
    expect(screen.getAllByRole("checkbox")).toHaveLength(33);
    expect(box("docs/f00.md").checked).toBe(true);
    expect(box("docs/f19.md").checked).toBe(true);
    expect(box("docs/f20.md").checked).toBe(false);
    expect(screen.getByRole("status").textContent).toBe("20 of 20 chosen.");
    expect(upload().disabled).toBe(false);
    // Swap one for another.
    fireEvent.click(box("docs/f03.md"));
    fireEvent.click(box("docs/f30.md"));
    expect(box("docs/f03.md").checked).toBe(false);
    expect(box("docs/f30.md").checked).toBe(true);
    expect(screen.getByRole("status").textContent).toBe("20 of 20 chosen.");
    expect(upload().disabled).toBe(false);
    expect(screen.getByTestId("extra").textContent).toBe("19"); // 20 files sent in place of the 1 zip
  });

  test("test_1214_t02_upload_sends_exactly_the_chosen_members_each_as_its_own_file", async () => {
    let sent: File[] = [];
    const other = new File(["# other"], "other.md");
    render(<Review files={[other, makeZip(many(33), "export.zip")]} used={10} onUpload={f => { sent = f; }} />);
    await chooser();
    // Room: 20 - 10 in the project - 1 other file = 9. The first 9 are ticked; swap f00 for f32.
    expect(screen.getByRole("status").textContent).toBe("9 of 9 chosen.");
    fireEvent.click(box("docs/f00.md"));
    fireEvent.click(box("docs/f32.md"));
    fireEvent.click(upload());
    await waitFor(() => expect(sent.length).toBeGreaterThan(0));
    expect(sent[0]).toBe(other);
    expect(sent.slice(1).map(f => f.name)).toEqual(["f01.md", "f02.md", "f03.md", "f04.md", "f05.md", "f06.md", "f07.md", "f08.md", "f32.md"]);
    expect(sent.some(f => f.name.endsWith(".zip"))).toBe(false); // the zip itself is not uploaded
    expect(await sent[9]!.text()).toBe("# 32");
  });

  test("test_1214_t03_choosing_more_than_the_room_left_disables_upload_with_the_reason", async () => {
    render(<Review files={[makeZip(many(33), "export.zip")]} used={15} />);
    await chooser();
    expect(screen.getByRole("status").textContent).toBe("5 of 5 chosen.");
    expect(upload().disabled).toBe(false);
    fireEvent.click(box("docs/f10.md"));
    expect(upload().disabled).toBe(true);
    expect(screen.getByRole("alert").textContent).toContain("You chose 6 files; the project has room for 5. Untick 1 to upload.");
    fireEvent.click(box("docs/f00.md"));
    expect(upload().disabled).toBe(false);
    expect(screen.queryByRole("alert")).toBeNull();
    // Nothing chosen from the zip: Upload waits, with the reason.
    for (const p of ["docs/f01.md", "docs/f02.md", "docs/f03.md", "docs/f04.md", "docs/f10.md"]) fireEvent.click(box(p));
    expect(upload().disabled).toBe(true);
    expect(screen.getByRole("alert").textContent).toContain("Choose at least one file from export.zip");
  });

  test("test_1214_t04_a_zip_that_fits_still_uploads_as_a_zip", async () => {
    let sent: File[] = [];
    const zip = makeZip(many(5), "small.zip");
    render(<Review files={[zip]} used={2} onUpload={f => { sent = f; }} />);
    await new Promise(r => setTimeout(r, 20));
    expect(screen.queryByRole("region", { name: "Choose the files to upload from the zip" })).toBeNull();
    fireEvent.click(upload());
    await waitFor(() => expect(sent).toEqual([zip]));
  });

  test("test_1214_t04_a_member_that_cannot_be_unzipped_uploads_nothing_and_says_why", async () => {
    let sent: File[] | undefined;
    const good = new Uint8Array(await makeZip(many(33), "broken.zip").arrayBuffer());
    good.set([0, 0, 0, 0], 0); // the first member's local header is damaged; the directory still lists it
    render(<Review files={[new File([good], "broken.zip")]} used={0} onUpload={f => { sent = f; }} />);
    await chooser();
    fireEvent.click(upload());
    expect((await screen.findByRole("alert")).textContent).toContain("could not be unzipped here (docs/f00.md is damaged)");
    expect(sent).toBeUndefined();
  });
});
