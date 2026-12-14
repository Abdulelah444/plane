/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { Node, mergeAttributes } from "@tiptap/core";
import { DOMParser } from "@tiptap/pm/model";
import type { MarkdownSerializerState } from "prosemirror-markdown";
import type { Node as ProseMirrorNode } from "@tiptap/pm/model";
// constants
import { CORE_EXTENSIONS } from "@/constants/extension";
// types
import { DEFAULT_SECTION_BLOCK_ATTRIBUTES, ESectionAttributeNames, ESectionLayout } from "./types";
import type { TSectionBlockAttributes } from "./types";

declare module "@tiptap/core" {
  interface Commands<ReturnType> {
    [CORE_EXTENSIONS.AI_SECTION]: {
      /**
       * Insert a copilot section block. ``contentHTML`` is the section body as
       * produced by the generator; it is parsed into block nodes.
       */
      insertAISection: (props: {
        sectionKey: string;
        name: string;
        version: string;
        contentHTML?: string;
        layout: ESectionLayout;
      }) => ReturnType;
    };
  }
}

/**
 * A copilot-generated document section.
 *
 * The tag name and every attribute here must match the sanitizer allowlist in
 * ``apps/api/plane/utils/content_validator.py``; anything not listed there is
 * stripped on save, which is why the attributes are data-* and explicit rather
 * than a single JSON blob.
 */
export const AISectionExtensionConfig = Node.create({
  name: CORE_EXTENSIONS.AI_SECTION,
  group: "block",
  // A section always wraps its own blocks so a refresh can replace content
  // without disturbing the surrounding document.
  content: "block+",
  defining: true,
  selectable: true,
  draggable: false,

  addAttributes() {
    return {
      [ESectionAttributeNames.KEY]: {
        default: DEFAULT_SECTION_BLOCK_ATTRIBUTES[ESectionAttributeNames.KEY],
        parseHTML: (element: HTMLElement) => element.getAttribute(ESectionAttributeNames.KEY),
        renderHTML: (attributes: TSectionBlockAttributes) => ({
          [ESectionAttributeNames.KEY]: attributes[ESectionAttributeNames.KEY],
        }),
      },
      [ESectionAttributeNames.NAME]: {
        default: DEFAULT_SECTION_BLOCK_ATTRIBUTES[ESectionAttributeNames.NAME],
        parseHTML: (element: HTMLElement) => element.getAttribute(ESectionAttributeNames.NAME),
        renderHTML: (attributes: TSectionBlockAttributes) => ({
          [ESectionAttributeNames.NAME]: attributes[ESectionAttributeNames.NAME],
        }),
      },
      [ESectionAttributeNames.VERSION]: {
        default: DEFAULT_SECTION_BLOCK_ATTRIBUTES[ESectionAttributeNames.VERSION],
        parseHTML: (element: HTMLElement) => element.getAttribute(ESectionAttributeNames.VERSION),
        renderHTML: (attributes: TSectionBlockAttributes) => ({
          [ESectionAttributeNames.VERSION]: attributes[ESectionAttributeNames.VERSION],
        }),
      },
      [ESectionAttributeNames.STATUS]: {
        default: DEFAULT_SECTION_BLOCK_ATTRIBUTES[ESectionAttributeNames.STATUS],
        parseHTML: (element: HTMLElement) => element.getAttribute(ESectionAttributeNames.STATUS),
        renderHTML: (attributes: TSectionBlockAttributes) => ({
          [ESectionAttributeNames.STATUS]: attributes[ESectionAttributeNames.STATUS],
        }),
      },
      [ESectionAttributeNames.LAYOUT]: {
        default: DEFAULT_SECTION_BLOCK_ATTRIBUTES[ESectionAttributeNames.LAYOUT],
        parseHTML: (element: HTMLElement) => element.getAttribute(ESectionAttributeNames.LAYOUT),
        renderHTML: (attributes: TSectionBlockAttributes) => ({
          [ESectionAttributeNames.LAYOUT]: attributes[ESectionAttributeNames.LAYOUT],
        }),
      },
    };
  },

  parseHTML() {
    return [
      {
        tag: `ai-section[${ESectionAttributeNames.KEY}]`,
      },
    ];
  },

  renderHTML({ HTMLAttributes }) {
    return ["ai-section", mergeAttributes(HTMLAttributes), 0];
  },

  addCommands() {
    return {
      insertAISection:
        (props) =>
        ({ commands, editor }) => {
          if (!props.sectionKey) return false;

          // Parse the generated HTML with this editor's own schema so a body
          // containing lists or tables becomes real nodes rather than text.
          let content: unknown = [{ type: "paragraph" }];
          if (props.contentHTML && editor) {
            const container = document.createElement("div");
            container.innerHTML = props.contentHTML;
            const parsed = DOMParser.fromSchema(editor.schema).parse(container);
            const nodes: unknown[] = [];
            parsed.forEach((child) => {
              // A section requires at least one block; empty documents are
              // replaced by a placeholder paragraph below.
              nodes.push(child.toJSON());
            });
            if (nodes.length > 0) content = nodes;
          }

          return commands.insertContent({
            type: this.name,
            attrs: {
              [ESectionAttributeNames.KEY]: props.sectionKey,
              [ESectionAttributeNames.NAME]: props.name,
              [ESectionAttributeNames.VERSION]: props.version,
              [ESectionAttributeNames.LAYOUT]: props.layout,
            },
            content: content as never,
          });
        },
    };
  },

  addStorage() {
    return {
      markdown: {
        serialize(state: MarkdownSerializerState, node: ProseMirrorNode) {
          const attrs = node.attrs as TSectionBlockAttributes;
          const name = attrs[ESectionAttributeNames.NAME];
          // Headings keep the section readable when markdown is exported; the
          // key travels as an HTML comment so a round-trip can rebuild it.
          if (name) state.write(`## ${name}\n\n`);
          state.renderContent(node);
          state.closeBlock(node);
        },
      },
    };
  },
});
