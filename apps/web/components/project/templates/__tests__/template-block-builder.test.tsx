/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it } from "vitest";
// local imports
import { TemplateBlockBuilder } from "../template-block-builder";
import type { TFormatBlock } from "../template-format";

/** A harness that keeps the builder's blocks in React state, like the settings form. */
function Harness(props: { initial: TFormatBlock[]; onBlocks?: (blocks: TFormatBlock[]) => void }) {
  const [blocks, setBlocks] = useState<TFormatBlock[]>(props.initial);
  return (
    <TemplateBlockBuilder
      blocks={blocks}
      onChange={(next) => {
        setBlocks(next);
        props.onBlocks?.(next);
      }}
      sectionOptions={[]}
    />
  );
}

const table = (columns: { key: string; label: string }[]): TFormatBlock => ({ type: "table", columns });

describe("TemplateBlockBuilder columns", () => {
  it("deletes the clicked column and keeps the rest, even with duplicate keys", async () => {
    const user = userEvent.setup();
    render(
      <Harness
        initial={[
          table([
            { key: "a", label: "A" },
            { key: "b", label: "B1" },
            { key: "b", label: "B2" },
          ]),
        ]}
      />
    );

    // Open the block, then remove the first column (A).
    await user.click(screen.getByRole("button", { name: /Table · 3 columns/ }));
    const removeButtons = screen.getAllByRole("button", { name: "Remove column" });
    await user.click(removeButtons[0]);

    const labels = screen.getAllByPlaceholderText("Column label").map((input) => (input as HTMLInputElement).value);
    expect(labels).toEqual(["B1", "B2"]);
  });

  it("keeps focus while typing in the key box", async () => {
    const user = userEvent.setup();
    render(<Harness initial={[table([{ key: "abc", label: "Abc" }])]} />);

    await user.click(screen.getByRole("button", { name: /Table · 1 column/ }));
    const keyInput = screen.getByPlaceholderText("key");
    await user.click(keyInput);
    await user.keyboard("{Backspace}");

    expect(document.activeElement).toBe(keyInput);
    expect((keyInput as HTMLInputElement).value).toBe("ab");
  });

  it("keeps focus while typing in the label box", async () => {
    const user = userEvent.setup();
    render(<Harness initial={[table([{ key: "abc", label: "Abc" }])]} />);

    await user.click(screen.getByRole("button", { name: /Table · 1 column/ }));
    const labelInput = screen.getByPlaceholderText("Column label");
    await user.click(labelInput);
    await user.keyboard("{Backspace}");

    expect(document.activeElement).toBe(labelInput);
    expect((labelInput as HTMLInputElement).value).toBe("Ab");
  });

  it("gives a new column a key that is not already used", async () => {
    const user = userEvent.setup();
    let latest: TFormatBlock[] = [];
    render(
      <Harness
        initial={[
          table([
            { key: "column-1", label: "A" },
            { key: "column-2", label: "B" },
          ]),
        ]}
        onBlocks={(blocks) => {
          latest = blocks;
        }}
      />
    );

    await user.click(screen.getByRole("button", { name: /Table · 2 columns/ }));
    // Remove the first column, then add one: the new key must not collide with column-2.
    await user.click(screen.getAllByRole("button", { name: "Remove column" })[0]);
    await user.click(screen.getByRole("button", { name: "Add column" }));

    const keys = latest[0].columns?.map((column) => column.key);
    // column-1 was freed by the delete, so it is reused; the point is no collision.
    expect(keys).toEqual(["column-2", "column-1"]);
    expect(new Set(keys).size).toBe(keys?.length);
  });
});

describe("TemplateBlockBuilder checklist", () => {
  it("starts with no fixed items and adds a blank one on demand", async () => {
    const user = userEvent.setup();
    render(<Harness initial={[{ type: "checklist", fixed_items: [] }]} />);

    // The block's own toggle is the button with aria-expanded (the "+ Checklist"
    // add button has none).
    await user.click(screen.getByRole("button", { name: /Checklist/, expanded: false }));
    expect(screen.queryByPlaceholderText("Every listed test is green.")).toBeNull();

    await user.click(screen.getByRole("button", { name: "Add fixed item" }));
    expect(screen.getByPlaceholderText("Every listed test is green.")).toBeTruthy();
  });
});

describe("TemplateBlockBuilder title and table fields", () => {
  it("always shows the block title box", async () => {
    const user = userEvent.setup();
    render(<Harness initial={[{ type: "prose" }]} />);

    await user.click(screen.getByRole("button", { name: /Prose/, expanded: false }));
    expect(screen.getByPlaceholderText("Integration tests")).toBeTruthy();
  });

  it("offers columns for a table card field", async () => {
    const user = userEvent.setup();
    render(<Harness initial={[{ type: "cards", fields: [{ key: "f", label: "F", kind: "table" }] }]} />);

    await user.click(screen.getByRole("button", { name: /Cards · 1 field/, expanded: false }));
    // The table field shows its own column editor.
    expect(screen.getByText("Columns")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Add column" }));
    expect(screen.getAllByPlaceholderText("Column label").length).toBeGreaterThan(0);
  });
});
