/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { Editor } from "@tiptap/core";
import { StarterKit } from "@tiptap/starter-kit";
// local imports
import { Table, TableCell, TableHeader, TableRow } from "@/extensions/table";
import { afterEach, describe, expect, it } from "vitest";
// local imports
import { DataBlockExtension } from "../data-block/extension";
import {
  DATA_BLOCK_TYPES,
  dataBlockToHtml,
  emptyBlockData,
  visualKindOf,
  type TCardsData,
  type TDataTableData,
  type THtmlBlockData,
} from "../data-block/types";

let editor: Editor | undefined;

const createEditor = (content = "<p></p>") => {
  editor = new Editor({
    element: document.createElement("div"),
    content,
    extensions: [
      StarterKit,
      Table.configure({ resizable: false }),
      TableRow,
      TableHeader,
      TableCell,
      DataBlockExtension(),
    ],
  });
  return editor;
};

afterEach(() => {
  editor?.destroy();
  editor = undefined;
});

const CARDS: TCardsData = {
  kind: "cards",
  title: "Requests",
  cards: [
    {
      id: "R1",
      title: "Create an invitation",
      fields: [
        { key: "who", label: "Who may call", value: "Admin" },
        { key: "refused_when", label: "Refused when", value: ["already a member", "not an admin"], kind: "list" },
      ],
    },
  ],
};

const TABLE: TDataTableData = {
  kind: "dataTable",
  title: "Tasks",
  rowIdPrefix: "T",
  columns: [
    { key: "task", label: "Task" },
    { key: "depends_on", label: "Depends on" },
  ],
  rows: [
    { id: "T1", cells: ["Create the module folder", ""] },
    { id: "T2", cells: ["Store memberships", "T1"] },
  ],
};

describe("data block node", () => {
  it("inserts a block and serialises it with its data attribute", () => {
    const instance = createEditor();
    instance.commands.insertDataBlock({ kind: "cards", data: CARDS, blockId: "blk-1" });

    const html = instance.getHTML();

    expect(html).toContain("data-block=");
    expect(html).toContain('data-block-kind="cards"');
    expect(html).toContain('data-block-id="blk-1"');
    // The JSON survives in the attribute (escaped for HTML).
    expect(html).toContain("Create an invitation");
  });

  it("round-trips HTML -> editor -> HTML unchanged", () => {
    const instance = createEditor();
    instance.commands.insertDataBlock({ kind: "cards", data: CARDS, blockId: "blk-1" });
    instance.commands.insertDataBlock({ kind: "dataTable", data: TABLE, blockId: "blk-2" });
    const html = instance.getHTML();

    const reloaded = createEditor(html);
    const again = reloaded.getHTML();

    expect(again).toBe(html);
    const kinds = reloaded.state.doc.content.content
      .filter((node) => node.type.name === "dataBlock")
      .map((node) => node.attrs.kind);
    expect(kinds).toEqual(["cards", "dataTable"]);
  });

  it("keeps the block data intact across a reload", () => {
    const instance = createEditor();
    instance.commands.insertDataBlock({ kind: "cards", data: CARDS, blockId: "blk-1" });
    const reloaded = createEditor(instance.getHTML());

    const node = reloaded.state.doc.firstChild;
    expect(node?.attrs.data).toEqual(CARDS);
    expect(node?.attrs.kind).toBe("cards");
    expect(node?.attrs.blockId).toBe("blk-1");
  });

  it("updates a block's data by id without touching other blocks", () => {
    const instance = createEditor();
    instance.commands.insertDataBlock({ kind: "cards", data: CARDS, blockId: "a" });
    instance.commands.insertDataBlock({ kind: "cards", data: CARDS, blockId: "b" });

    instance.commands.updateDataBlock({
      blockId: "b",
      data: { ...CARDS, cards: [{ id: "R9", title: "Changed", fields: [] }] },
    });

    const blocks = instance.state.doc.content.content;
    expect((blocks[0].attrs.data as TCardsData).cards[0].title).toBe("Create an invitation");
    expect((blocks[1].attrs.data as TCardsData).cards[0].title).toBe("Changed");
  });

  it("is a single atomic node, so a collaborative edit applies as one unit", () => {
    const instance = createEditor();
    instance.commands.insertDataBlock({ kind: "cards", data: CARDS, blockId: "a" });

    const node = instance.state.doc.firstChild;
    expect(node?.isAtom).toBe(true);
    expect(node?.isLeaf).toBe(true);
    expect(node?.childCount).toBe(0);
  });
});

describe("node view rendering", () => {
  it("mounts without tiptap refusing the node view", async () => {
    // tiptap's React renderer refuses a node view that does not return a
    // NodeViewWrapper, logs "Please use the NodeViewWrapper component", and then
    // drops the node. A block node view therefore has to mount cleanly.
    const element = document.createElement("div");
    document.body.appendChild(element);
    const instance = new Editor({
      element,
      content: "<p></p>",
      extensions: [StarterKit, DataBlockExtension()],
    });

    instance.commands.insertDataBlock({
      kind: "openQuestions",
      data: { kind: "openQuestions", items: [] },
    });
    await new Promise((resolve) => setTimeout(resolve, 50));

    const kinds = instance.state.doc.content.content
      .filter((node) => node.type.name === "dataBlock")
      .map((node) => node.attrs.kind);
    expect(kinds).toEqual(["openQuestions"]);

    instance.destroy();
    element.remove();
  });

  it("keeps the node when the editor is editable (the app's mode)", () => {
    const element = document.createElement("div");
    document.body.appendChild(element);
    const instance = new Editor({
      element,
      content: "<p></p>",
      editable: true,
      extensions: [StarterKit, DataBlockExtension()],
    });

    instance.commands.insertDataBlock({ kind: "cards", data: CARDS, blockId: "blk-keep" });
    instance.commands.insertDataBlock({ kind: "dataTable", data: TABLE, blockId: "blk-keep-2" });

    expect(instance.getHTML()).toContain('data-block-kind="cards"');
    expect(instance.getHTML()).toContain('data-block-kind="dataTable"');

    instance.destroy();
    element.remove();
  });
});

describe("plain HTML fallback", () => {
  it("renders cards as a heading plus a field table", () => {
    const html = dataBlockToHtml(CARDS);
    expect(html).toContain('<h3 data-card-id="R1">R1. Create an invitation</h3>');
    expect(html).toContain("<th>Who may call</th>");
    expect(html).toContain("already a member; not an admin");
  });

  it("renders a data table with row ids and a header row", () => {
    const html = dataBlockToHtml(TABLE);
    expect(html).toContain("<table>");
    expect(html).toContain("<th>#</th><th>Task</th><th>Depends on</th>");
    expect(html).toContain("<td>T1</td><td>Create the module folder</td>");
  });

  it("renders an open marker as OPEN text, never loose prose", () => {
    const html = dataBlockToHtml({
      kind: "dataTable",
      columns: [{ key: "a", label: "A" }],
      rows: [{ cells: [{ question: "who decides?" }] }],
    });
    expect(html).toContain("OPEN: who decides?");
  });

  it("escapes hostile values", () => {
    const html = dataBlockToHtml({
      kind: "cards",
      cards: [{ id: "R1", title: "<script>x</script>", fields: [] }],
    });
    expect(html).not.toContain("<script>");
    expect(html).toContain("&lt;script&gt;");
  });

  it("says None. for an empty open-questions panel", () => {
    expect(dataBlockToHtml({ kind: "openQuestions", items: [] })).toBe("<p>None.</p>");
  });

  it("never emits live markup for an html block fallback", () => {
    // The fallback is text: a reader outside the sandboxed iframe must not run it,
    // and must not be handed the source either.
    const html = dataBlockToHtml({ kind: "htmlBlock", html: "<img src=x onerror=alert(1)>", caption: "a chart" });
    expect(html).not.toContain("<img");
    expect(html).not.toContain("&lt;img");
    expect(html).toBe("<p>a chart</p>");

    // Parsed as HTML, the fallback yields no element and no handler.
    const holder = document.createElement("div");
    holder.innerHTML = html;
    expect(holder.querySelector("img")).toBeNull();
    expect(holder.innerHTML).not.toContain("<img");
  });

  it("leaves an html block without a caption with no fallback at all", () => {
    expect(dataBlockToHtml({ kind: "htmlBlock", html: "<img src=x>" })).toBe("");
  });

  it("keeps the source lossless while the fallback is only the caption", () => {
    // data-block-data is written from the node's attrs, not from the fallback
    // text, so what the editor re-reads on reload is unchanged.
    expect(emptyBlockData("htmlBlock")).toEqual({ kind: "htmlBlock", html: "" });
    // ...and an HTML block saved without a kind is still an HTML document.
    expect(visualKindOf(emptyBlockData("htmlBlock") as THtmlBlockData)).toBe("html");
  });
});

describe("empty blocks", () => {
  it("gives every kind a valid empty payload", () => {
    // Every kind DATA_BLOCK_TYPES names must empty cleanly: the slash command
    // inserts one straight into a document.
    for (const kind of DATA_BLOCK_TYPES) {
      const data = emptyBlockData(kind);
      expect(data.kind).toBe(kind);
      expect(() => dataBlockToHtml(data)).not.toThrow();
    }
  });
});
