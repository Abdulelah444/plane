/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { Extension, type Editor } from "@tiptap/core";
import type { Node as PMNode } from "@tiptap/pm/model";
import { Plugin, PluginKey } from "@tiptap/pm/state";
import { Decoration, DecorationSet } from "@tiptap/pm/view";
// types
import type { TAIHandler } from "@/types";
import { CORE_EXTENSIONS } from "@/constants/extension";

export type SectionRegenerateStorage = {
  onRegenerateSection?: TAIHandler["onRegenerateSection"];
};

const PLUGIN_KEY = new PluginKey("section-regenerate");

const HEADING = CORE_EXTENSIONS.HEADING;
const PARAGRAPH = CORE_EXTENSIONS.PARAGRAPH;

/**
 * A template section is a heading directly followed by a ``data-hint`` paragraph
 * (its prompt). This is plain content, not an ``aiSection`` block, so it needs
 * its own lightweight regenerate affordance: a small button that fades in next to
 * the body when the body is hovered or focused.
 */
const SectionRegenerateExtension = (aiHandler?: TAIHandler) => {
  const storage: SectionRegenerateStorage = {
    onRegenerateSection: aiHandler?.onRegenerateSection,
  };

  return Extension.create({
    name: "sectionRegenerate",
    addStorage() {
      return storage;
    },
    addProseMirrorPlugins() {
      return [sectionRegeneratePlugin(storage, this.editor)];
    },
  });
};

/** Position just past the section body: the next top-level heading, else doc end. */
function sectionBodyEnd(doc: PMNode, paragraphPos: number): number {
  let end = paragraphPos;
  let stop = false;
  doc.forEach((node, offset) => {
    if (stop || offset < paragraphPos) return;
    if (offset > paragraphPos && node.type.name === HEADING) {
      stop = true;
      return;
    }
    end = offset + node.nodeSize;
  });
  return end;
}

/**
 * Replace a section's body in place: delete from the hint paragraph to the next
 * heading (or document end) and insert the regenerated HTML, then re-apply the
 * hint to the first inserted paragraph so the section stays re-generatable.
 */
export function replaceSectionBody(editor: Editor, paragraphPos: number, bodyHTML: string, hint: string): void {
  const doc = editor.state.doc;
  const paragraph = doc.nodeAt(paragraphPos);
  if (!paragraph) return;

  const from = paragraphPos;
  const to = sectionBodyEnd(doc, paragraphPos);

  editor.chain().focus().deleteRange({ from, to }).insertContentAt(from, bodyHTML).run();

  // Re-apply the hint to the first inserted paragraph (if it is one) so the
  // section can be regenerated again.
  const paragraphType = editor.schema.nodes[PARAGRAPH];
  const inserted = editor.state.doc.nodeAt(from);
  if (inserted && inserted.type === paragraphType && hint) {
    const attrs = { ...inserted.attrs, hint };
    editor.view.dispatch(editor.state.tr.setNodeMarkup(from, paragraphType, attrs));
  }
}

const sectionRegeneratePlugin = (storage: SectionRegenerateStorage, editor: Editor) => {
  return new Plugin({
    key: PLUGIN_KEY,
    props: {
      decorations: (state) => {
        if (!storage.onRegenerateSection) return null;
        const decorations: Decoration[] = [];
        let headingText = "";
        let headingPos = -1;

        state.doc.forEach((node, offset) => {
          if (node.type.name === HEADING) {
            headingText = node.textContent;
            headingPos = offset;
            return;
          }
          if (node.type.name !== PARAGRAPH) return;
          if (typeof node.attrs.hint !== "string" || !node.attrs.hint) return;
          if (headingPos === -1) return;

          const prompt = node.attrs.hint;
          const paragraphPos = offset;

          // Hover/focus reveal: mark the body so the pill fades in beside it.
          decorations.push(Decoration.node(paragraphPos, offset + node.nodeSize, { class: "group/section relative" }));
          decorations.push(
            Decoration.widget(paragraphPos + 1, () => buildButton({ heading: headingText, prompt, paragraphPos }))
          );
        });

        return DecorationSet.create(state.doc, decorations);
      },
    },
  });

  function buildButton(section: { heading: string; prompt: string; paragraphPos: number }): HTMLSpanElement {
    const wrap = document.createElement("span");
    wrap.className =
      "section-regenerate pointer-events-none absolute -left-1 top-0 z-10 -translate-x-full opacity-0 transition-opacity group-hover/section:opacity-100 group-focus-within/section:opacity-100";

    const button = document.createElement("button");
    button.type = "button";
    button.className =
      "pointer-events-auto inline-flex items-center gap-1 rounded-sm bg-surface-2 px-1.5 py-0.5 text-caption-sm-regular text-tertiary shadow-sm hover:text-primary";
    button.title = "Regenerate this section";
    button.innerHTML =
      '<svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M21 12a9 9 0 1 1-2.64-6.36"/><path d="M21 3v6h-6"/></svg>' +
      "<span>Regenerate</span>";

    button.addEventListener("click", async (event) => {
      event.preventDefault();
      event.stopPropagation();
      if (!storage.onRegenerateSection) return;

      const doc = editor.state.doc;
      const bodyEnd = sectionBodyEnd(doc, section.paragraphPos);
      const currentBody = doc.textBetween(section.paragraphPos, bodyEnd, "\n", " ").trim();

      button.classList.add("pointer-events-none", "opacity-60");

      try {
        const html = await storage.onRegenerateSection({
          heading: section.heading,
          prompt: section.prompt,
          currentBody,
        });
        if (html) replaceSectionBody(editor, section.paragraphPos, html, section.prompt);
      } finally {
        button.classList.remove("pointer-events-none", "opacity-60");
      }
    });

    wrap.appendChild(button);
    return wrap;
  }
};

export default SectionRegenerateExtension;
