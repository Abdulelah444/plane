/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { Editor } from "@tiptap/core";
import { StarterKit } from "@tiptap/starter-kit";
import { afterEach, describe, expect, it } from "vitest";
// local imports
import { TemplateSectionExtension } from "../template-section/extension";

let editor: Editor | undefined;

const createEditor = (content = "<p></p>", handlers?: Parameters<typeof TemplateSectionExtension>[0]) => {
  editor = new Editor({
    element: document.createElement("div"),
    content,
    extensions: [StarterKit, TemplateSectionExtension(handlers)],
  });
  return editor;
};

afterEach(() => {
  editor?.destroy();
  editor = undefined;
});

describe("template-section node", () => {
  it("serializes the attributes the sanitizer allows, with no prompt text", () => {
    const instance = createEditor();

    instance.commands.insertTemplateSection({
      templateId: "tpl-1",
      sectionId: "what",
      heading: "What it is",
    });

    const html = instance.getHTML();

    expect(html).toContain('data-template-section="true"');
    expect(html).toContain('data-template-id="tpl-1"');
    expect(html).toContain('data-section-id="what"');
    expect(html).toContain('data-status="empty"');
    expect(html).toContain("<h2>What it is</h2>");
  });

  it("parses its own output back into a section node (round trip)", () => {
    const instance = createEditor();
    instance.commands.insertTemplateSection({ templateId: "tpl-1", sectionId: "what", heading: "What it is" });
    const html = instance.getHTML();

    const reloaded = createEditor(html);
    const node = reloaded.state.doc.firstChild;

    expect(node?.type.name).toBe("templateSection");
    expect(node?.attrs["data-template-id"]).toBe("tpl-1");
    expect(node?.attrs["data-section-id"]).toBe("what");
    // Stable round trip: same HTML.
    expect(reloaded.getHTML()).toBe(html);
  });

  it("reads as a heading plus content for an unknown consumer", () => {
    const instance = createEditor();
    instance.commands.insertTemplateSection({ templateId: "t", sectionId: "s", heading: "H" });
    const html = instance.getHTML();
    // Even without understanding the node, the heading text is present.
    expect(html).toContain("H");
    expect(html).toContain("<h2>");
  });

  it("inserts multiple sections in order without nesting", () => {
    const instance = createEditor();
    instance.commands.insertTemplateSections([
      { templateId: "t", sectionId: "a", heading: "A" },
      { templateId: "t", sectionId: "b", heading: "B" },
    ]);

    const html = instance.getHTML();
    const count = (html.match(/data-template-section="true"/g) || []).length;
    expect(count).toBe(2);
    expect(html.indexOf("<h2>A</h2>")).toBeLessThan(html.indexOf("<h2>B</h2>"));
  });
});
