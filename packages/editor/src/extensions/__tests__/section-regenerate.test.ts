/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { Editor } from "@tiptap/core";
import { Document } from "@tiptap/extension-document";
import { Heading } from "@tiptap/extension-heading";
import { Text } from "@tiptap/extension-text";
import { afterEach, describe, expect, it } from "vitest";
// local imports
import { SectionHintParagraph } from "../section-paragraph";
import SectionRegenerateExtension, { replaceSectionBody } from "../section-regenerate";

let editor: Editor | undefined;

afterEach(() => {
  editor?.destroy();
  editor = undefined;
});

const createEditor = (content = "<p></p>") => {
  editor = new Editor({
    element: document.createElement("div"),
    content,
    extensions: [Document, Text, Heading, SectionHintParagraph, SectionRegenerateExtension()],
  });
  return editor;
};

const hintParagraphPos = (instance: Editor): number => {
  let position = -1;
  instance.state.doc.descendants((node, pos) => {
    if (position === -1 && node.type.name === "paragraph" && node.attrs.hint) position = pos;
  });
  return position;
};

describe("section regenerate", () => {
  it("replaces a section body while preserving the hint", () => {
    const instance = createEditor('<h2>What happened</h2><p data-hint="explain it">old body</p>');
    const pos = hintParagraphPos(instance);

    replaceSectionBody(instance, pos, "<p>new body</p>", "explain it");

    const html = instance.getHTML();
    expect(html).toContain("new body");
    expect(html).not.toContain("old body");
    // The hint survives so the section can be regenerated again.
    expect(html).toContain('data-hint="explain it"');
  });

  it("removes trailing body paragraphs up to the next heading, not past it", () => {
    const instance = createEditor('<h2>One</h2><p data-hint="p">old</p><p>more text</p><h2>Two</h2><p>keep me</p>');
    const pos = hintParagraphPos(instance);

    replaceSectionBody(instance, pos, "<p>fresh</p>", "p");

    const html = instance.getHTML();
    expect(html).toContain("fresh");
    expect(html).not.toContain("more text");
    // The following section is untouched.
    expect(html).toContain("Two");
    expect(html).toContain("keep me");
  });

  it("replaces the last section through the end of the document", () => {
    const instance = createEditor('<h2>Only</h2><p data-hint="h">stale</p>');
    const pos = hintParagraphPos(instance);

    replaceSectionBody(instance, pos, "<p>renewed</p>", "h");

    const html = instance.getHTML();
    expect(html).toContain("renewed");
    expect(html).not.toContain("stale");
    expect(html).toContain("Only");
  });
});
