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
import { AICopilotService } from "@plane/services";
import type { TAISectionTemplate } from "@plane/types";

const copilotService = new AICopilotService();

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

export const useSectionGeneration = (props: TUseSectionGenerationProps) => {
  const { workspaceSlug, projectId, layout } = props;
  const [isGenerating, setIsGenerating] = useState(false);

  const settingsKey = projectId ? `PROJECT_AI_SETTINGS_${workspaceSlug}_${projectId}` : null;
  const { data } = useSWR(settingsKey, () =>
    projectId ? copilotService.getProjectAISettings(workspaceSlug, projectId) : null
  );

  // Both are derived from SWR data; memoise so the callbacks below stay stable
  // and the editor does not rebuild on every render.
  const sections = useMemo(() => data?.sections ?? [], [data]);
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

  /**
   * Insert the section template as empty, named, editable blocks — the
   * "dividers" the user fills in by hand. No document or model call needed.
   */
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

  /**
   * Generate sections from a source document and insert them at the cursor.
   * Editing an existing block's content is still possible; this only adds.
   */
  const generateAndInsert = useCallback(
    async (getEditorRef: () => EditorRefApi | null, source: string) => {
      if (!projectId || !getEditorRef()) return;
      if (!source.trim()) {
        setToast({ type: "error", title: "Nothing to read", message: "Paste or upload a document first." });
        return;
      }
      if (sectionsForLayout.length === 0) {
        setToast({
          type: "error",
          title: "No sections configured",
          message: "Add sections in Project settings → AI, then try again.",
        });
        return;
      }

      setIsGenerating(true);
      try {
        const result = await copilotService.generateSections(workspaceSlug, projectId, {
          source,
          section_keys: sectionsForLayout.map((section) => section.key),
          // Work items store HTML; modules and pages store ProseMirror JSON.
          // The node parses HTML either way, so only HTML is requested.
          include_html: true,
          include_json: false,
        });

        const byKey = new Map(result.sections.map((section) => [section.key, section]));
        // Build all blocks first, then insert them in one batch: template order
        // preserved, and inserting one at a time would nest them into each other.
        const blocks = sectionsForLayout
          .map((template) => {
            const generated = byKey.get(template.key);
            if (!generated) return null;
            return {
              sectionKey: template.key,
              name: template.name,
              version: getSectionVersion(template),
              // A failed section is still inserted, empty, so the gap is visible
              // in the document instead of silently missing.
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
            message: failed.map((section) => section.name).join(", "),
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
    [layout, projectId, sectionsForLayout, workspaceSlug]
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
