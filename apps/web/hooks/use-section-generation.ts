/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useCallback, useMemo } from "react";
import useSWR from "swr";
// plane imports
import type { EditorRefApi } from "@plane/editor";
import { ESectionLayout } from "@plane/editor";
import { setToast } from "@plane/blocks/toast";
import { TemplateService } from "@plane/services";
import type { TAISectionTemplate } from "@plane/types";
// local imports
import { templateSectionsToHtml } from "@/components/copilot/template-section-html";

const templateService = new TemplateService();

/** A section's version, still used by the page's AI menu. */
export const getSectionVersion = (section: Pick<TAISectionTemplate, "name" | "prompt">): string => {
  const input = `${section.name}\u0000${section.prompt}`;
  let hash = 0x811c9dc5;
  for (let index = 0; index < input.length; index += 1) {
    hash ^= input.charCodeAt(index);
    hash = Math.imul(hash, 0x01000193);
  }
  return (hash >>> 0).toString(36);
};

type TUseSectionGenerationProps = {
  workspaceSlug: string;
  projectId: string | null;
  layout: ESectionLayout;
};

/**
 * The page editor's template flow.
 *
 * Pages now use the same two things as work items: `templateSection` nodes and
 * the generation job. Applying a template inserts empty sections carrying only
 * ids; a section's prompt lives in the database and is never written into the
 * page. Because the document shape is identical, the page's blocks, the Checks
 * strip and the plain HTML fallback all work here too.
 */
export const useSectionGeneration = (props: TUseSectionGenerationProps) => {
  const { workspaceSlug, projectId, layout } = props;

  const key = projectId ? `PROJECT_PAGE_TEMPLATE_${workspaceSlug}_${projectId}` : null;
  const { data: templates } = useSWR(key, () =>
    projectId ? templateService.list(workspaceSlug, projectId, "page") : Promise.resolve([])
  );

  const pageTemplate = useMemo(
    () => templates?.find((template) => template.is_default) ?? templates?.[0] ?? null,
    [templates]
  );

  // The shape the page's AI menu still consumes (key/name/prompt/order/...).
  const sections = useMemo<TAISectionTemplate[]>(
    () =>
      pageTemplate?.sections.map((section, index) => ({
        key: section.key ?? section.id ?? `s-${section.order ?? index}`,
        name: section.heading,
        prompt: section.prompt,
        order: section.order ?? index,
        target: "page" as const,
        enabled: true,
      })) ?? [],
    [pageTemplate]
  );

  const sectionsForLayout = useMemo(
    () => sections.filter((section) => section.enabled && section.target === layout),
    [sections, layout]
  );

  const currentSectionVersion = useCallback(
    (sectionKey: string) => {
      const section = sections.find((candidate) => candidate.key === sectionKey);
      return section ? getSectionVersion(section) : undefined;
    },
    [sections]
  );

  /** Insert the template's sections, empty, as `templateSection` nodes. */
  const insertEmptySections = useCallback(
    (getEditorRef: () => EditorRefApi | null) => {
      const editor = getEditorRef();
      if (!editor || !pageTemplate) return;
      editor.insertTemplateSections(
        pageTemplate.sections.map((section, index) => ({
          templateId: pageTemplate.id,
          sectionId: section.key ?? section.id ?? `s-${section.order ?? index}`,
          heading: section.heading,
        }))
      );
    },
    [pageTemplate]
  );

  /**
   * Apply a template to the page as section nodes.
   *
   * This replaces the old per-section "fill from document" flow: generation is a
   * job now (start it from the section menu), and nothing lands in the page until
   * a section is accepted. Applying a template only inserts empty sections.
   */
  const generateAndInsert = useCallback(
    async (getEditorRef: () => EditorRefApi | null) => {
      const editor = getEditorRef();
      if (!pageTemplate) {
        setToast({
          type: "error",
          title: "No page template",
          message: "Add sections to this project's page template, then try again.",
        });
        return;
      }
      if (!editor) return;

      // Only insert into an untouched page: replacing a person's writing is the
      // editor's own decision to make, not this hook's.
      const html = editor.getDocument().html ?? "";
      const untouched = !html || html === "<p></p>" || html === "";
      if (!untouched) {
        const proceed = window.confirm("This page already has content. Add the template's sections at the cursor?");
        if (!proceed) return;
      }

      editor.insertContent(templateSectionsToHtml(pageTemplate));
    },
    [pageTemplate]
  );

  return {
    sections: sectionsForLayout,
    hasTemplate: sections.length > 0,
    template: pageTemplate,
    currentSectionVersion,
    generateAndInsert,
    insertEmptySections,
  };
};
