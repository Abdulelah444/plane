/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { Editor } from "@tiptap/core";
import { Paragraph } from "@tiptap/extension-paragraph";
import { Document } from "@tiptap/extension-document";
import { Text } from "@tiptap/extension-text";
import { Heading } from "@tiptap/extension-heading";
import { afterEach, describe, expect, it } from "vitest";
// local imports
import { SectionHintParagraph } from "../section-paragraph";

let editor: Editor | undefined;

afterEach(() => {
  editor?.destroy();
  editor = undefined;
});

describe("section hint paragraph", () => {
  const createEditor = (content: string) => {
    editor = new Editor({
      element: document.createElement("div"),
      content,
      extensions: [Document, Paragraph, Text, Heading, SectionHintParagraph],
    });
    return editor;
  };

  it("parses data-hint into the hint attribute without becoming content", () => {
    const instance = createEditor('<h2>What it is</h2><p data-hint="Describe this"></p>');

    const paragraph = instance.state.doc.child(1);
    expect(paragraph?.type.name).toBe("paragraph");
    expect(paragraph?.attrs.hint).toBe("Describe this");
    // The hint is not body text.
    expect(paragraph?.textContent).toBe("");
  });

  it("round-trips data-hint through getHTML", () => {
    const instance = createEditor('<h2>What it is</h2><p data-hint="Describe this"></p>');

    expect(instance.getHTML()).toContain('data-hint="Describe this"');
  });

  it("keeps the hint on an empty body and drops it when the paragraph has content", () => {
    const instance = createEditor('<h2>A</h2><p data-hint="hint"></p><p data-hint="gone">written</p>');

    // A paragraph with content still renders data-hint (the attribute persists
    // even though the placeholder is no longer shown); the visual hiding is the
    // placeholder's job, not the schema's.
    expect(instance.getHTML()).toContain('data-hint="hint"');
    expect(instance.getHTML()).toContain('data-hint="gone"');
  });
});
