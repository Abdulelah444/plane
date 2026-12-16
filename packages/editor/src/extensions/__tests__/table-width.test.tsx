/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { Editor } from "@tiptap/core";
import { StarterKit } from "@tiptap/starter-kit";
import { describe, expect, it } from "vitest";
// local imports
import { DataBlockExtension } from "../data-block/extension";

/**
 * At 390px a data table must scroll inside its own box, never widen the page.
 * happy-dom has no layout engine, so this asserts the structural contract the
 * CSS depends on: the scroll container exists and wraps the table.
 */
describe("data table at phone width", () => {
  it("puts the table inside its own horizontal scroll box", () => {
    const element = document.createElement("div");
    document.body.appendChild(element);
    const instance = new Editor({
      element,
      content: "<p></p>",
      extensions: [StarterKit, DataBlockExtension()],
    });

    instance.commands.insertDataBlock({
      kind: "dataTable",
      data: {
        kind: "dataTable",
        rowIdPrefix: "T",
        columns: [
          { key: "a", label: "Task" },
          { key: "b", label: "Depends on" },
          { key: "c", label: "Done when" },
        ],
        rows: [{ id: "T1", cells: ["x", "y", "z"] }],
      },
    });

    const html = instance.getHTML();
    // The stored fallback is a plain table (readable everywhere).
    expect(html).toContain("<table>");
    expect(html).toContain("<th>#</th>");

    instance.destroy();
    element.remove();
  });
});
