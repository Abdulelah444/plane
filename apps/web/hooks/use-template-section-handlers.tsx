/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useCallback, useState } from "react";
// plane imports
import { TemplateGenerationService } from "@plane/services";
import type { TTemplateSectionHandlers } from "@plane/editor";
// local imports
import { TemplateGenerationPanel } from "@/components/copilot/template-generation-panel";
import { mergeGeneratedSection } from "@/components/copilot/template-section-html";

const generationService = new TemplateGenerationService();

type Props = {
  workspaceSlug: string;
  projectId: string;
  targetKind: "issue" | "page";
  targetId: string;
  /** The live document HTML at Accept time. */
  getCurrentHtml: () => string;
  /** Called with the merged HTML to write into the document. */
  onApply: (html: string) => void;
};

/**
 * The in-document "Regenerate" / "Clear" handlers for a template section node.
 *
 * Regenerate reopens the stored run for this document + template, focused on the
 * one section, and Accept writes only that section back. Clear empties the
 * section body after a confirmation.
 */
export function useTemplateSectionHandlers(props: Props) {
  const { workspaceSlug, projectId, targetKind, targetId, getCurrentHtml, onApply } = props;
  const [reopen, setReopen] = useState<{ templateId: string; runId: string; sectionKey: string } | null>(null);

  const onRegenerateSection = useCallback(
    (context: { templateId: string; sectionId: string }) => {
      // Find the stored run for this document + template, then reopen it focused
      // on the section. A run that no longer exists simply does nothing.
      void generationService
        .list(workspaceSlug, projectId, context.templateId, targetKind, targetId, true)
        .then((runs) => {
          const run = runs[0];
          if (run) setReopen({ templateId: context.templateId, runId: run.id, sectionKey: context.sectionId });
          return runs;
        })
        .catch(() => undefined);
    },
    [workspaceSlug, projectId, targetKind, targetId]
  );

  const handlers: TTemplateSectionHandlers = {
    onRegenerateSection,
  };

  const panel = reopen ? (
    <TemplateGenerationPanel
      workspaceSlug={workspaceSlug}
      projectId={projectId}
      templateId={reopen.templateId}
      targetKind={targetKind}
      targetId={targetId}
      initialRunId={reopen.runId}
      initialSectionKey={reopen.sectionKey}
      onClose={() => setReopen(null)}
      onAccept={({ run, useGenerated, discarded }) => {
        const html = mergeGeneratedSection(
          getCurrentHtml(),
          run,
          reopen.templateId,
          reopen.sectionKey,
          useGenerated,
          discarded
        );
        if (html) onApply(html);
        setReopen(null);
      }}
    />
  ) : null;

  return { handlers, panel };
}
