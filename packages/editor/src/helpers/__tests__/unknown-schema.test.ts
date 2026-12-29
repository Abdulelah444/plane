/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { getSchema } from "@tiptap/core";
import { yXmlFragmentToProseMirrorRootNode } from "@tiptap/y-tiptap";
import { StarterKit } from "@tiptap/starter-kit";
import { describe, expect, it } from "vitest";
import * as Y from "yjs";
import { CommentMark, CommentSpot } from "@/extensions/comment";
import { unknownSchemaExtensions, unknownSchemaNames } from "../unknown-schema";

const baseExtensions = [StarterKit, CommentMark, CommentSpot];
const baseSchema = getSchema(baseExtensions);

/** A Y doc holding a paragraph of text with a known mark, plus an unknown node/mark. */
function buildDoc() {
  const doc = new Y.Doc();
  const fragment = doc.getXmlFragment("default");

  // A known paragraph with a known comment mark and an unknown mark on a text run.
  const paragraph = new Y.XmlElement("paragraph");
  const text = new Y.XmlText();
  text.insert(0, "before ", { comment: { threadId: "t1" } });
  text.insert("before ".length, "mystery", { futureMark: {} });
  text.insert("before mystery".length, " after");
  paragraph.insert(0, [text]);
  fragment.insert(0, [paragraph]);

  // An unknown block node.
  const unknownBlock = new Y.XmlElement("futureBlock");
  fragment.insert(1, [unknownBlock]);

  return doc;
}

describe("unknown node/mark tolerance", () => {
  it("finds the unknown node and mark names the schema lacks", () => {
    const doc = buildDoc();
    expect(unknownSchemaNames(doc, baseSchema)).toEqual({ nodes: ["futureBlock"], marks: ["futureMark"] });
  });

  it("registers placeholders named after the unknowns", () => {
    const doc = buildDoc();
    const extensions = unknownSchemaExtensions(doc, baseSchema);
    expect(extensions.map((extension) => extension.name)).toEqual(["futureBlock", "futureMark"]);
  });

  it("loses the paragraph text and drops the unknown node without the placeholders", () => {
    // Why the placeholders exist: y-tiptap catches the schema error for the
    // unknown mark and deletes the Y text, and drops the unknown element.
    const doc = buildDoc();
    const root = yXmlFragmentToProseMirrorRootNode(doc.getXmlFragment("default"), baseSchema);
    expect(root.textContent).toBe("");
    expect(doc.getXmlFragment("default").length).toBe(1);
  });

  it("parses the document with placeholders, keeping the rest of the text intact", () => {
    const doc = buildDoc();
    const extensions = [...baseExtensions, ...unknownSchemaExtensions(doc, baseSchema)];
    const schema = getSchema(extensions);

    const root = yXmlFragmentToProseMirrorRootNode(doc.getXmlFragment("default"), schema);
    const text = root.textContent;

    expect(text).toContain("before ");
    expect(text).toContain("mystery");
    expect(text).toContain(" after");
    // The unknown block is a neutral placeholder node, not a dropped element.
    const names: string[] = [];
    root.descendants((node) => {
      names.push(node.type.name);
      return undefined;
    });
    expect(names).toContain("futureBlock");
  });
});
