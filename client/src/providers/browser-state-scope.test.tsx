import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { afterEach, expect, test } from "vitest";

import { BrowserStateScopeProvider, useBrowserStateScope } from "./browser-state-scope";

afterEach(() => sessionStorage.clear());

test("a changed actor/workspace discards existing editor state before rendering the next owner", () => {
  function Editor() {
    const owner = useBrowserStateScope();
    const [value, setValue] = useState("");
    return (
      <label>
        {owner}
        <input
          aria-label="Draft"
          value={value}
          onChange={(event) => setValue(event.target.value)}
        />
      </label>
    );
  }
  const view = render(
    <BrowserStateScopeProvider scope="owner-a">
      <Editor />
    </BrowserStateScopeProvider>,
  );
  fireEvent.change(screen.getByRole("textbox", { name: "Draft" }), {
    target: { value: "private draft" },
  });
  view.rerender(
    <BrowserStateScopeProvider scope="owner-a">
      <Editor />
    </BrowserStateScopeProvider>,
  );
  expect(screen.getByRole("textbox", { name: "Draft" })).toHaveProperty("value", "private draft");
  view.rerender(
    <BrowserStateScopeProvider scope="owner-b">
      <Editor />
    </BrowserStateScopeProvider>,
  );
  expect(screen.getByRole("textbox", { name: "Draft" })).toHaveProperty("value", "");
});
