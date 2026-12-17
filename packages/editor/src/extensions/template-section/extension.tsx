/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { mergeAttributes, Node } from "@tiptap/core";
import { ReactNodeViewRenderer } from "@tiptap/react";
// types
import type { TAIHandler } from "@/types";
// local imports
import { TemplateSectionBlock } from "./block";
import { TemplateSectionCollapseState } from "./store";
import {
  ETemplateSectionStatus,
  SECTION_ID_ATTRIBUTE,
  TEMPLATE_ID_ATTRIBUTE,
  TEMPLATE_SECTION_MARKER_ATTRIBUTE,
  TEMPLATE_SECTION_STATUS_ATTRIBUTE,
  type TTemplateSectionStorage,
} from "./types";

declare module "@tiptap/core" {
  interface Commands<ReturnType> {
    templateSection: {
      /** Insert one template section (heading + empty body) at the cursor. */
      insertTemplateSection: (props: { templateId: string; sectionId: string; heading: string }) => ReturnType;
      /** Insert several template sections at once, in order. */
      insertTemplateSections: (
        sections: Array<{ templateId: string; sectionId: string; heading: string }>
      ) => ReturnType;
    };
  }
}

const toSectionContent = (heading: string) => {
  const content: unknown[] = [{ type: "heading", attrs: { level: 2 }, content: [{ type: "text", text: heading }] }];
  content.push({ type: "paragraph" });
  return content;
};

/**
 * A template section: a heading plus an editable body, wrapped so it can be
 * identified (templateId + sectionId + status) and collapsed. The body is
 * ordinary editor content (paragraphs, tables, task lists, callouts).
 *
 * Serializes as ``<section data-template-section data-template-id data-section-id
 * data-status>`` containing an ``<h2>`` and the body, so an unknown reader still
 * sees a heading followed by content. No prompt text is ever stored here.
 */
export const TemplateSectionExtension = (handlers?: TAIHandler["templateSectionHandlers"]) =>
  Node.create({
    name: "templateSection",
    group: "block",
    content: "block+",
    defining: true,
    selectable: true,
    draggable: false,

    addAttributes() {
      return {
        [TEMPLATE_SECTION_MARKER_ATTRIBUTE]: {
          default: "true",
          parseHTML: (element: HTMLElement) => element.getAttribute(TEMPLATE_SECTION_MARKER_ATTRIBUTE) || "true",
          renderHTML: () => ({ [TEMPLATE_SECTION_MARKER_ATTRIBUTE]: "true" }),
        },
        [TEMPLATE_ID_ATTRIBUTE]: {
          default: "",
          parseHTML: (element: HTMLElement) => element.getAttribute(TEMPLATE_ID_ATTRIBUTE) || "",
          renderHTML: (attributes: Record<string, string>) => ({
            [TEMPLATE_ID_ATTRIBUTE]: attributes[TEMPLATE_ID_ATTRIBUTE] || "",
          }),
        },
        [SECTION_ID_ATTRIBUTE]: {
          default: "",
          parseHTML: (element: HTMLElement) => element.getAttribute(SECTION_ID_ATTRIBUTE) || "",
          renderHTML: (attributes: Record<string, string>) => ({
            [SECTION_ID_ATTRIBUTE]: attributes[SECTION_ID_ATTRIBUTE] || "",
          }),
        },
        [TEMPLATE_SECTION_STATUS_ATTRIBUTE]: {
          default: ETemplateSectionStatus.EMPTY,
          parseHTML: (element: HTMLElement) =>
            element.getAttribute(TEMPLATE_SECTION_STATUS_ATTRIBUTE) || ETemplateSectionStatus.EMPTY,
          renderHTML: (attributes: Record<string, string>) => ({
            [TEMPLATE_SECTION_STATUS_ATTRIBUTE]:
              attributes[TEMPLATE_SECTION_STATUS_ATTRIBUTE] || ETemplateSectionStatus.EMPTY,
          }),
        },
      };
    },

    parseHTML() {
      return [{ tag: `section[${TEMPLATE_SECTION_MARKER_ATTRIBUTE}]` }];
    },

    renderHTML({ HTMLAttributes }) {
      return ["section", mergeAttributes(HTMLAttributes), 0];
    },

    addStorage() {
      const storage: TTemplateSectionStorage = { handlers, collapseState: new TemplateSectionCollapseState() };
      return storage;
    },

    addNodeView() {
      return ReactNodeViewRenderer(TemplateSectionBlock);
    },

    addCommands() {
      return {
        insertTemplateSection:
          (props) =>
          ({ commands }) =>
            commands.insertContent({
              type: this.name,
              attrs: {
                [TEMPLATE_ID_ATTRIBUTE]: props.templateId,
                [SECTION_ID_ATTRIBUTE]: props.sectionId,
                [TEMPLATE_SECTION_STATUS_ATTRIBUTE]: ETemplateSectionStatus.EMPTY,
              },
              content: toSectionContent(props.heading) as never,
            }),
        insertTemplateSections:
          (sections) =>
          ({ commands }) =>
            commands.insertContent(
              sections.map((props) => ({
                type: this.name,
                attrs: {
                  [TEMPLATE_ID_ATTRIBUTE]: props.templateId,
                  [SECTION_ID_ATTRIBUTE]: props.sectionId,
                  [TEMPLATE_SECTION_STATUS_ATTRIBUTE]: ETemplateSectionStatus.EMPTY,
                },
                content: toSectionContent(props.heading) as never,
              })) as never
            ),
      };
    },
  });
