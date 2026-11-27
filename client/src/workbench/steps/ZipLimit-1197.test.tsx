// #1197 (BUG-06): the review dialog warns about a zip that would be half-uploaded, and Upload waits for the go-ahead.
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, test } from "vitest";

import { makeZip } from "../api/zipFixture.test-util";
import { useZipLimit } from "./ZipLimit";

function Review({ files, used }: { files: File[]; used: number }) {
  const zip = useZipLimit(files, used);
  return <>{zip.notice}<button disabled={zip.blocked}>Upload</button></>;
}
const many = (n: number) => Array.from({ length: n }, (_, i) => ({ path: `docs/f${String(i).padStart(2, "0")}.md`, data: `# ${i}` }));
const upload = () => screen.getByRole("button", { name: "Upload" }) as HTMLButtonElement;

afterEach(cleanup);

describe("#1197 zip limit notice", () => {
  test("test_1197_t04_the_notice_names_what_is_left_out_and_blocks_upload_until_agreed", async () => {
    // #1214: a zip the browser can unzip gets a chooser instead; this one records a method it cannot (bzip2).
    render(<Review files={[makeZip(many(33).map(m => ({ ...m, method: 12 })), "export.zip")]} used={0} />);
    const notice = await screen.findByRole("alert");
    expect(notice.textContent).toContain("export.zip has 33 files.");
    expect(notice.textContent).toContain("Only 19 are added; 14 files will be left out.");
    expect(screen.getByText("docs/f32.md")).toBeTruthy();
    expect(notice.textContent).not.toMatch(/ARCHIVE_LIMIT|FILE_LIMIT_REACHED/);
    expect(upload().disabled).toBe(true);
    fireEvent.click(screen.getByLabelText("Upload anyway and leave 14 files out"));
    expect(upload().disabled).toBe(false);
  });

  test("test_1197_t05_a_zip_that_fits_shows_no_notice_and_does_not_block", async () => {
    render(<Review files={[makeZip(many(5), "small.zip")]} used={2} />);
    await screen.findByRole("button", { name: "Upload" });
    await new Promise(r => setTimeout(r, 20));
    expect(screen.queryByRole("alert")).toBeNull();
    expect(upload().disabled).toBe(false);
  });
});
