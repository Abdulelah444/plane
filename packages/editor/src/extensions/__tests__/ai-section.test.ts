/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { Editor } from "@tiptap/core";
import { StarterKit } from "@tiptap/starter-kit";
import { afterEach, describe, expect, it } from "vitest";
// local imports
import { AISectionExtension } from "../ai-section/extension";

import { ESectionAttributeNames, ESectionLayout, ESectionStatus } from "../ai-section/types";

let editor: Editor | undefined;

const createEditor = (content = "<p></p>") => {
  editor = new Editor({
    element: document.createElement("div"),
    content,
    extensions: [StarterKit, AISectionExtension()],
  });
  return editor;
};

afterEach(() => {
  editor?.destroy();
  editor = undefined;
});

describe("ai-section node", () => {
  it("serializes the attributes the API sanitizer allows", () => {
    const instance = createEditor();

    instance.commands.insertAISection({
      sectionKey: "api-design",
      name: "API design",
      version: "v1",
      layout: ESectionLayout.ISSUE,
      contentHTML: "<p>POST /v1/things</p>",
    });

    const html = instance.getHTML();

    // Tag and every attribute here must exist in the allowlist in
    // apps/api/plane/utils/content_validator.py, or the block is stripped on
    // the next save.
    expect(html).toContain("<ai-section");
    expect(html).toContain('data-section-key="api-design"');
    expect(html).toContain('data-section-name="API design"');
    expect(html).toContain('data-template-version="v1"');
    expect(html).toContain('data-status="generated"');
    expect(html).toContain('data-layout="issue"');
  });

  it("parses its own output back into a section node", () => {
    const instance = createEditor();
    instance.commands.insertAISection({
      sectionKey: "api-design",
      name: "API design",
      version: "v1",
      layout: ESectionLayout.ISSUE,
      contentHTML: "<p>POST /v1/things</p>",
    });
    const html = instance.getHTML();

    // Round-trip through a fresh editor the way a reload would.
    const reloaded = createEditor(html);
    const node = reloaded.state.doc.firstChild;

    expect(node?.type.name).toBe("aiSection");
    expect(node?.attrs[ESectionAttributeNames.KEY]).toBe("api-design");
    expect(node?.attrs[ESectionAttributeNames.NAME]).toBe("API design");
    expect(node?.attrs[ESectionAttributeNames.VERSION]).toBe("v1");
    expect(node?.attrs[ESectionAttributeNames.STATUS]).toBe(ESectionStatus.GENERATED);
    expect(node?.attrs[ESectionAttributeNames.LAYOUT]).toBe(ESectionLayout.ISSUE);
  });

  it("keeps generated block structure, not escaped text", () => {
    const instance = createEditor();
    instance.commands.insertAISection({
      sectionKey: "endpoints",
      name: "Endpoints",
      version: "v1",
      layout: ESectionLayout.PAGE,
      contentHTML: "<h2>Endpoints</h2><ul><li><p>GET /v1/things</p></li></ul><p>Done.</p>",
    });

    const node = instance.state.doc.firstChild;
    const childTypes = node?.content.content.map((child) => child.type.name);

    expect(childTypes).toEqual(["heading", "bulletList", "paragraph"]);
  });

  it("falls back to an empty paragraph when there is no content", () => {
    const instance = createEditor();

    instance.commands.insertAISection({
      sectionKey: "empty",
      name: "Empty",
      version: "v1",
      layout: ESectionLayout.ISSUE,
    });

    expect(instance.state.doc.firstChild?.type.name).toBe("aiSection");
    expect(instance.state.doc.firstChild?.childCount).toBe(1);
    expect(instance.state.doc.firstChild?.firstChild?.type.name).toBe("paragraph");
  });

  it("rejects a section without a key", () => {
    const instance = createEditor();

    const result = instance.commands.insertAISection({
      sectionKey: "",
      name: "No key",
      version: "v1",
      layout: ESectionLayout.ISSUE,
    });

    expect(result).toBe(false);
    expect(instance.state.doc.firstChild?.type.name).not.toBe("aiSection");
  });

  it("survives a JSON round-trip, which is how module and page docs persist", () => {
    const instance = createEditor();
    instance.commands.insertAISection({
      sectionKey: "what-it-is",
      name: "What it is",
      version: "v2",
      layout: ESectionLayout.PAGE,
      contentHTML: "<p>Purpose.</p>",
    });

    const json = instance.getJSON();
    const restored = createEditor(json as never);
    const node = restored.state.doc.firstChild;

    expect(node?.type.name).toBe("aiSection");
    expect(node?.attrs[ESectionAttributeNames.KEY]).toBe("what-it-is");
    expect(node?.attrs[ESectionAttributeNames.VERSION]).toBe("v2");
  });

  it("keeps user edits inside a section", () => {
    const instance = createEditor(
      '<ai-section data-section-key="k" data-section-name="N" data-template-version="v1" data-status="generated" data-layout="issue"><p>generated</p></ai-section>'
    );

    instance.commands.insertContentAt({ from: 3, to: 3 }, "<p>typed</p>");
    const node = instance.state.doc.firstChild;

    expect(node?.type.name).toBe("aiSection");
    expect(node?.textContent).toContain("typed");
  });
});

describe("ai-section node config", () => {
  it("declares exactly the attributes the sanitizer knows about", () => {
    // Guards against someone adding an attribute here and forgetting the API
    // allowlist, which silently drops it on save.
    const instance = createEditor();
    const node = instance.schema.nodes.aiSection;
    const declared = Object.keys(node.spec.attrs ?? {}).toSorted();

    expect(declared).toEqual(Object.values(ESectionAttributeNames).toSorted());
  });

  it("is a block node with required content", () => {
    const instance = createEditor();
    const node = instance.schema.nodes.aiSection;

    expect(node.isBlock).toBe(true);
    expect(node.spec.content).toBe("block+");
  });

  it("renders the tag the sanitizer allows", () => {
    const instance = createEditor();
    instance.commands.insertAISection({
      sectionKey: "k",
      name: "N",
      version: "v1",
      layout: ESectionLayout.ISSUE,
      contentHTML: "<p>body</p>",
    });

    // A canvas node view wraps content in a div, so the serialized output is
    // the source of truth for what reaches stored HTML.
    expect(instance.getHTML()).toContain("<ai-section");
  });
});
