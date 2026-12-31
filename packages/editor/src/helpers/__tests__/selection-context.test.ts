/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { Editor, Mark } from "@tiptap/core";
import { StarterKit } from "@tiptap/starter-kit";
import { Table, TableCell, TableHeader, TableRow } from "@/extensions/table";
// local extensions
import { CodeBlock } from "@/extensions/code/code-block";
import { afterEach, describe, expect, it } from "vitest";
// local extensions
import { CommentMark } from "@/extensions/comment";
import { DataBlockExtension } from "@/extensions/data-block/extension";
// local imports
import { describeSelectionShape, inferTextKind, readSelectionContext, selectionOutline } from "../selection-context";

/**
 * The `data-open` mark an open marker carries in a generated document (the template
 * renderer writes `OPEN: <question>` into one). Stands in for the inline styling so a
 * test can select exactly the question text.
 */
const OpenMarkerMark = Mark.create({
  name: "openMarker",
  parseHTML: () => [{ tag: "span[data-open]" }],
  renderHTML: () => ["span", { "data-open": "true" }, 0],
});

let editor: Editor | undefined;

const createEditor = (content: string) => {
  editor = new Editor({
    element: document.createElement("div"),
    content,
    extensions: [
      StarterKit.configure({ codeBlock: false }),
      // The editor's code block is its own extension (and must come after the starter kit).
      CodeBlock,
      Table.configure({ resizable: false }),
      TableRow,
      TableHeader,
      TableCell,
      DataBlockExtension(),
      CommentMark,
      OpenMarkerMark,
    ],
  });
  return editor;
};

const selectText = (instance: Editor, text: string) => {
  let found = false;
  instance.state.doc.descendants((node, pos) => {
    if (found || !node.isText || !node.text?.includes(text)) return;
    instance.commands.setTextSelection({
      from: pos + node.text.indexOf(text),
      to: pos + node.text.indexOf(text) + text.length,
    });
    found = true;
  });
  expect(found).toBe(true);
};

afterEach(() => {
  editor?.destroy();
  editor = undefined;
});

describe("what kind of text a selection is", () => {
  it("reads a code block as code", () => {
    const instance = createEditor("<pre><code>const a = 1;</code></pre>");
    selectText(instance, "const a = 1;");
    expect(inferTextKind(instance, "const a = 1;")).toBe("code");
  });

  it("reads the editor's own code-block node as code", () => {
    const instance = createEditor("<pre><code>const a = 1;</code></pre>");
    selectText(instance, "const a = 1;");
    const kind = inferTextKind(instance, "const a = 1;");

    expect(instance.state.selection.$from.parent.type.name).toBe("codeBlock");
    expect(kind).toBe("code");
  });

  it("reads a table cell as a table cell", () => {
    const instance = createEditor("<table><tr><th>Refused when</th></tr><tr><td>not an admin</td></tr></table>");
    selectText(instance, "not an admin");
    expect(inferTextKind(instance, "not an admin")).toBe("table_cell");
  });

  it("reads a list item as a list", () => {
    const instance = createEditor("<ul><li><p>first point</p></li></ul>");
    selectText(instance, "first point");
    expect(inferTextKind(instance, "first point")).toBe("list");
  });

  it("reads a path or a test call as a test name", () => {
    const instance = createEditor("<p>requests &gt; create</p>");
    selectText(instance, "requests > create");
    expect(inferTextKind(instance, "requests > create")).toBe("test_name");
  });

  it("reads a paragraph as prose", () => {
    const instance = createEditor("<p>Invitations expire after seven days.</p>");
    selectText(instance, "Invitations expire");
    expect(inferTextKind(instance, "Invitations expire")).toBe("prose");
  });
});

describe("the context sent with a selection", () => {
  it("names the table's column header and its row", () => {
    const instance = createEditor(
      "<table><tr><th>#</th><th>Refused when</th></tr><tr><td>R3</td><td>the caller is not an admin</td></tr></table>"
    );
    selectText(instance, "the caller is not an admin");

    const context = readSelectionContext(instance, "the caller is not an admin");

    expect(context.text_kind).toBe("table_cell");
    expect(context.column_label).toBe("Refused when");
    expect(context.row_label).toBe("R3");
  });

  it("collects the document outline in order", () => {
    const instance = createEditor("<h2>What it is</h2><p>text</p><h2>Requests</h2><p>more</p>");

    expect(selectionOutline(instance)).toEqual(["What it is", "Requests"]);
  });

  it("notices an open marker in the selection", () => {
    // An open item is rendered with the question carrying the `data-open` mark, so the
    // selection a person makes is exactly the question the marker raises.
    const instance = createEditor(
      '<p><strong>OPEN:</strong> <span data-open="true">Should an admin extend expiry?</span></p>'
    );
    selectText(instance, "Should an admin extend expiry?");
    const marker = readSelectionContext(instance, "Should an admin extend expiry?");

    // Often the person selects past the chip's edge; the words then carry the marker.
    const words = readSelectionContext(instance, "OPEN: Should an admin extend expiry?");

    expect(instance.view.dom.querySelector("[data-open]")?.textContent).toBe("Should an admin extend expiry?");
    expect(marker.selection_has_open).toBe(true);
    expect(words.selection_has_open).toBe(true);
  });

  it("collects open markers from the data block the selection sits in", () => {
    const data = {
      kind: "dataTable",
      title: "Requests",
      columns: [
        { key: "request", label: "Request" },
        { key: "refused", label: "Refused when" },
      ],
      rows: [{ id: "T2", cells: ["List invitations", { question: "Who may see them?" }] }],
    };
    // The block is an atom with no text, so a selection in a paragraph beside it is "on"
    // it: the question the block raises still belongs to that selection.
    // The block's data attribute carries the JSON, escaped as HTML (its quotes).
    const instance = createEditor(
      "<p>before the table</p>" +
        `<div data-block="true" data-block-kind="dataTable" data-block-id="blk-1" data-block-data="${JSON.stringify(data).replace(/"/g, "&quot;")}"></div>` +
        "<p>after the table</p>"
    );
    selectText(instance, "before the table");
    const context = readSelectionContext(instance, "before the table");

    expect(instance.state.doc.child(1).type.name).toBe("dataBlock");
    expect(context.block_type).toBe("dataTable");
    expect(context.open_markers).toEqual(["Who may see them?"]);
  });

  it("notices an open marker written as a chip and its question", () => {
    // What the template renderer writes inside a section paragraph.
    const instance = createEditor("<p><span><strong>OPEN</strong> — Should an admin extend expiry?</span></p>");
    selectText(instance, "Should an admin extend expiry?");
    const context = readSelectionContext(instance, "Should an admin extend expiry?");

    expect(context.selection_has_open).toBe(true);
  });

  it("does not call a later, unrelated sentence an open marker", () => {
    const instance = createEditor("<p><span><strong>OPEN</strong> — First question. A plain sentence here.</p>");
    selectText(instance, "A plain sentence");

    expect(readSelectionContext(instance, "A plain sentence").selection_has_open).toBe(false);
  });

  it("keeps the surrounding paragraph as context", () => {
    const instance = createEditor(
      "<p>Invitations expire after seven days. We do not retry sending an invitation email.</p>"
    );
    selectText(instance, "after seven days");

    const context = readSelectionContext(instance, "after seven days");

    expect(context.near_text).toContain("Invitations expire after seven days.");
    expect(context.selection_shape).toBe("a few words (3)");
  });

  it("does not throw on a full-document selection over a data block", () => {
    // Ctrl+A selects the whole document: the selection resolves to the document root,
    // whose parent is not a textblock, so the nearest-block walk must not call
    // `$from.start(-1)` (which throws) when a data block is present.
    const data = {
      kind: "cards",
      title: "Requests",
      cards: [{ id: "R1", title: "Create an invitation", fields: [] }],
    };
    const instance = createEditor(
      "<p>before</p>" +
        `<div data-block="true" data-block-kind="cards" data-block-id="blk-1" data-block-data="${JSON.stringify(data).replace(/"/g, "&quot;")}"></div>` +
        "<p>after</p>"
    );
    instance.commands.selectAll();

    expect(() => readSelectionContext(instance, "before\nafter")).not.toThrow();
  });

  it("describes a selection's shape in words", () => {
    expect(describeSelectionShape("one")).toBe("a few words (1)");
    expect(describeSelectionShape("a b c d")).toBe("a sentence (4 words)");
    expect(describeSelectionShape("one\ntwo")).toBe("several lines");
  });
});
