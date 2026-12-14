/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { Editor } from "@tiptap/core";
import { StarterKit } from "@tiptap/starter-kit";
import { TaskItem } from "@tiptap/extension-task-item";
import { TaskList } from "@tiptap/extension-task-list";
import { afterEach, describe, expect, it } from "vitest";
// local imports
import { AISectionExtension } from "../ai-section/extension";

import { ESectionAttributeNames, ESectionLayout, ESectionStatus } from "../ai-section/types";

let editor: Editor | undefined;

const createEditor = (content = "<p></p>") => {
  editor = new Editor({
    element: document.createElement("div"),
    content,
    // TaskList/TaskItem mirror the real CoreEditorExtensions, so generated
    // checkboxes parse into real nodes rather than plain text.
    extensions: [StarterKit, TaskList, TaskItem, AISectionExtension()],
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
      layout: ESectionLayout.TASK,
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
    expect(html).toContain('data-layout="task"');
  });

  it("parses its own output back into a section node", () => {
    const instance = createEditor();
    instance.commands.insertAISection({
      sectionKey: "api-design",
      name: "API design",
      version: "v1",
      layout: ESectionLayout.TASK,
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
    expect(node?.attrs[ESectionAttributeNames.LAYOUT]).toBe(ESectionLayout.TASK);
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
      layout: ESectionLayout.TASK,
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
      layout: ESectionLayout.TASK,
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
      '<ai-section data-section-key="k" data-section-name="N" data-template-version="v1" data-status="generated" data-layout="task"><p>generated</p></ai-section>'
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
      layout: ESectionLayout.TASK,
      contentHTML: "<p>body</p>",
    });

    // A canvas node view wraps content in a div, so the serialized output is
    // the source of truth for what reaches stored HTML.
    expect(instance.getHTML()).toContain("<ai-section");
  });
});

describe("ai-section task lists", () => {
  it("parses generated checkbox HTML into taskList/taskItem nodes", () => {
    const instance = createEditor();
    const generatedHtml =
      '<ul data-type="taskList">' +
      '<li data-type="taskItem" data-checked="true"><label><input type="checkbox" checked="checked"><span></span></label><div><p>Done</p></div></li>' +
      '<li data-type="taskItem" data-checked="false"><label><input type="checkbox"><span></span></label><div><p>Todo</p></div></li>' +
      "</ul>";

    instance.commands.insertAISection({
      sectionKey: "criteria",
      name: "Acceptance criteria",
      version: "v1",
      layout: ESectionLayout.TASK,
      contentHTML: generatedHtml,
    });

    const section = instance.state.doc.firstChild;
    const firstChild = section?.firstChild;

    expect(section?.type.name).toBe("aiSection");
    expect(firstChild?.type.name).toBe("taskList");
    expect(firstChild?.childCount).toBe(2);
    expect(firstChild?.firstChild?.type.name).toBe("taskItem");
    expect(firstChild?.firstChild?.attrs.checked).toBe(true);
    expect(firstChild?.child(1)?.attrs.checked).toBe(false);
  });

  it("round-trips task lists through getHTML", () => {
    const instance = createEditor();
    instance.commands.insertAISection({
      sectionKey: "todo",
      name: "Todo",
      version: "v1",
      layout: ESectionLayout.TASK,
      contentHTML:
        '<ul data-type="taskList"><li data-type="taskItem" data-checked="false"><label><input type="checkbox"><span></span></label><div><p>Item</p></div></li></ul>',
    });

    const html = instance.getHTML();

    expect(html).toContain('data-type="taskList"');
    expect(html).toContain('data-type="taskItem"');
    expect(html).toContain('data-checked="false"');
  });
});

describe("ai-section empty template", () => {
  it("inserts a batch of empty sections in order", () => {
    const instance = createEditor();

    instance.commands.insertAISections([
      { sectionKey: "what-it-is", name: "What it is", version: "v1", layout: ESectionLayout.TASK },
      { sectionKey: "api-design", name: "API design", version: "v1", layout: ESectionLayout.TASK },
      { sectionKey: "open-questions", name: "Open questions", version: "v1", layout: ESectionLayout.TASK },
    ]);

    const nodes = instance.state.doc.content.content.filter((node) => node.type.name === "aiSection");
    expect(nodes.length).toBe(3);
    expect(nodes.map((node) => node.attrs[ESectionAttributeNames.NAME])).toEqual([
      "What it is",
      "API design",
      "Open questions",
    ]);
  });

  it("each empty section has an editable paragraph", () => {
    const instance = createEditor();
    instance.commands.insertAISection({ sectionKey: "k", name: "N", version: "v1", layout: ESectionLayout.TASK });

    const section = instance.state.doc.firstChild;
    expect(section?.type.name).toBe("aiSection");
    expect(section?.firstChild?.type.name).toBe("paragraph");
  });

  it("empty sections survive a full HTML round-trip", () => {
    const instance = createEditor();
    instance.commands.insertAISections([
      { sectionKey: "k", name: "N", version: "v1", layout: ESectionLayout.TASK },
      { sectionKey: "k2", name: "N2", version: "v1", layout: ESectionLayout.TASK },
    ]);

    const html = instance.getHTML();
    const restored = createEditor(html);

    const names = restored.state.doc.content.content
      .filter((node) => node.type.name === "aiSection")
      .map((node) => node.attrs[ESectionAttributeNames.NAME]);

    expect(names).toEqual(["N", "N2"]);
  });
});
