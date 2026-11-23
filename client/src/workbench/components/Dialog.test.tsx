import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeAll, describe, expect, test } from "vitest";

import { Dialog } from "./ui";

beforeAll(() => {
  HTMLDialogElement.prototype.showModal = function showModal() { this.setAttribute("open", ""); };
  HTMLDialogElement.prototype.close = function close() { this.removeAttribute("open"); };
});
afterEach(cleanup);

describe("Dialog labels (#991)", () => {
  test("test_991_two_dialogs_in_one_page_each_keep_their_own_name", () => {
    render(
      <div className="bam-wb">
        <Dialog open={false} title="System settings" onClose={() => {}} footer={null}>
          <p>settings</p>
        </Dialog>
        <Dialog open title="Retry Intake the RFQ" onClose={() => {}} footer={null}>
          <p>retry</p>
        </Dialog>
      </div>,
    );
    // the open dialog is named by its own title, not the first dialog's
    expect(screen.getByRole("dialog", { name: "Retry Intake the RFQ" })).toBeTruthy();
    const [first, second] = Array.from(document.querySelectorAll("dialog"));
    expect(first!.getAttribute("aria-labelledby")).not.toBe(second!.getAttribute("aria-labelledby"));
    const label = (d: Element) => document.getElementById(d.getAttribute("aria-labelledby")!)!.textContent;
    expect([label(first!), label(second!)]).toEqual(["System settings", "Retry Intake the RFQ"]);
  });
});
