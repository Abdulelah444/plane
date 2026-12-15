/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useCallback, useMemo, useState } from "react";
import useSWR from "swr";
// plane imports
import type { EditorRefApi } from "@plane/editor";
import { ESectionLayout } from "@plane/editor";
import { setToast } from "@plane/blocks/toast";
import { TemplateService } from "@plane/services";
import type { TAISectionTemplate } from "@plane/types";

const templateService = new TemplateService();

/**
 * A stable version for a section template, derived from the fields that change
 * its output. Storing it on a generated block lets us tell the user when the
 * prompt has moved on, instead of rewriting their document silently.
 */
export const getSectionVersion = (section: Pick<TAISectionTemplate, "name" | "prompt">): string => {
  const input = `${section.name}\u0000${section.prompt}`;
  // FNV-1a: small, dependency-free, and stable across sessions.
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
 * The page editor's section flow, now backed by the project's page template
 * (the default page template, or the first one) rather than the removed
 * ai_settings.sections config. The UI is unchanged; only the data source moved.
 */
export const useSectionGeneration = (props: TUseSectionGenerationProps) => {
  const { workspaceSlug, projectId, layout } = props;
  const [isGenerating, setIsGenerating] = useState(false);

  const key = projectId ? `PROJECT_PAGE_TEMPLATE_${workspaceSlug}_${projectId}` : null;
  const { data: templates } = useSWR(key, () =>
    projectId ? templateService.list(workspaceSlug, projectId, "page") : Promise.resolve([])
  );

  const pageTemplate = useMemo(
    () => templates?.find((template) => template.is_default) ?? templates?.[0] ?? null,
    [templates]
  );

  // Map the page template's sections onto the shape the editor's aiSection node
  // blocks expect (key/name/prompt/order/target/enabled).
  const sections = useMemo<TAISectionTemplate[]>(
    () =>
      pageTemplate?.sections.map((section, index) => ({
        key: section.id ?? `s-${section.order ?? index}`,
        name: section.heading,
        prompt: section.prompt,
        order: section.order ?? index,
        target: "page",
        enabled: true,
      })) ?? [],
    [pageTemplate]
  );

  const sectionsForLayout = useMemo(
    () => sections.filter((section) => section.enabled && section.target === layout),
    [sections, layout]
  );

  /** Version lookup handed to the editor so blocks can flag a stale prompt. */
  const currentSectionVersion = useCallback(
    (sectionKey: string) => {
      const section = sections.find((candidate) => candidate.key === sectionKey);
      return section ? getSectionVersion(section) : undefined;
    },
    [sections]
  );

  const insertEmptySections = useCallback(
    (getEditorRef: () => EditorRefApi | null) => {
      const editor = getEditorRef();
      if (!editor) return;
      editor.insertAISectionBlocks(
        sectionsForLayout.map((section) => ({
          sectionKey: section.key,
          name: section.name,
          version: getSectionVersion(section),
          layout,
        }))
      );
    },
    [layout, sectionsForLayout]
  );

  const generateAndInsert = useCallback(
    async (getEditorRef: () => EditorRefApi | null, source: string) => {
      if (!projectId || !pageTemplate || !getEditorRef()) return;
      if (!source.trim()) {
        setToast({ type: "error", title: "Nothing to read", message: "Paste or upload a document first." });
        return;
      }
      if (sectionsForLayout.length === 0) {
        setToast({
          type: "error",
          title: "No sections configured",
          message: "Add sections to this project's page template, then try again.",
        });
        return;
      }

      setIsGenerating(true);
      try {
        const result = await templateService.generate(workspaceSlug, projectId, pageTemplate.id, { source });

        // Results are keyed by the section heading; map back to template order.
        const byHeading = new Map(result.sections.map((section) => [section.heading, section]));
        const blocks = sectionsForLayout
          .map((template) => {
            const generated = byHeading.get(template.name);
            if (!generated) return null;
            return {
              sectionKey: template.key,
              name: template.name,
              version: getSectionVersion(template),
              contentHTML: generated.error ? undefined : generated.html,
              layout,
            };
          })
          .filter((block): block is NonNullable<typeof block> => block !== null);

        getEditorRef()?.insertAISectionBlocks(blocks);

        const failed = result.sections.filter((section) => section.error);
        if (failed.length > 0) {
          setToast({
            type: "error",
            title: `${failed.length} section(s) failed`,
            message: failed.map((section) => section.heading).join(", "),
          });
        }
        if (result.source_truncated) {
          setToast({
            type: "warning",
            title: "Long document",
            message: "The document was summarized first. Review the sections for missing detail.",
          });
        }
      } catch (caught) {
        const message =
          typeof caught === "object" && caught && "error" in caught
            ? String((caught as { error: string }).error)
            : "Section generation failed.";
        setToast({ type: "error", title: "Error", message });
      } finally {
        setIsGenerating(false);
      }
    },
    [layout, pageTemplate, projectId, sectionsForLayout, workspaceSlug]
  );

  return {
    isGenerating,
    sections: sectionsForLayout,
    hasTemplate: sections.length > 0,
    currentSectionVersion,
    generateAndInsert,
    insertEmptySections,
  };
};
