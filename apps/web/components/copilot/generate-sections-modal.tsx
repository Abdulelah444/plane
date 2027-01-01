/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
// plane imports
import { Button } from "@makeplane/propel/components/button";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogHeading,
  DialogMain,
  DialogTitle,
} from "@makeplane/propel/components/dialog";
import { ESectionLayout } from "@plane/editor";
import type { EditorRefApi } from "@plane/editor";
import { useTranslation } from "@plane/i18n";
// components
import { useSectionGeneration } from "@/hooks/use-section-generation";
import { TemplateGenerationPanel } from "@/components/copilot/template-generation-panel";
import { mergeGeneratedSections } from "@/components/copilot/template-section-html";

type Props = {
  isOpen: boolean;
  onClose: () => void;
  workspaceSlug: string;
  projectId: string | null;
  layout: ESectionLayout;
  /**
   * Getter rather than a ref: some hosts keep the editor ref as a plain value
   * (the page editor), others as a mutable ref (the issue modal).
   */
  getEditorRef: () => EditorRefApi | null;
  /** Optional starting text, e.g. the work item description already written. */
  initialSource?: string;
};

/**
 * Inserts this project's section template into the open editor.
 *
 * Two modes: insert the empty, named sections to fill in by hand, or generate
 * each section's body from a pasted/uploaded document. Everything already typed
 * stays; sections are added.
 */
export const GenerateSectionsModal = observer(function GenerateSectionsModal(props: Props) {
  const { isOpen, onClose, workspaceSlug, projectId, layout, getEditorRef } = props;
  const { t } = useTranslation();
  const { hasTemplate, template, insertEmptySections } = useSectionGeneration({
    workspaceSlug,
    projectId,
    layout,
  });

  const handleInsertTemplate = () => {
    insertEmptySections(getEditorRef);
    onClose();
  };

  return (
    <Dialog
      open={isOpen}
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <DialogContent size="lg">
        <DialogMain>
          <DialogHeader>
            <DialogHeading>
              <DialogTitle>{t("copilot.template_generation.sections_title")}</DialogTitle>
            </DialogHeading>
          </DialogHeader>

          <div className="flex flex-col gap-3 px-4 pb-4">
            {!hasTemplate ? (
              <p className="rounded-sm bg-warning-subtle px-3 py-2 text-body-sm-regular text-warning-primary">
                {t("copilot.template_generation.no_section_template")}
              </p>
            ) : (
              <>
                <div className="flex flex-col gap-2 rounded-md border border-subtle p-3">
                  <span className="text-body-sm-medium text-primary">
                    {t("copilot.template_generation.insert_section_template")}
                  </span>
                  <span className="text-body-sm-regular text-tertiary">
                    {t("copilot.template_generation.insert_section_template_body")}
                  </span>
                  <Button
                    variant="primary"
                    size="md"
                    stretch="auto"
                    label={t("copilot.template_generation.insert_template")}
                    onClick={handleInsertTemplate}
                  />
                </div>

                <div className="flex items-center gap-3 py-1">
                  <div className="bg-subtle h-px grow" />
                  <span className="text-caption-sm-regular text-tertiary">
                    {t("copilot.template_generation.or_generate_from_document")}
                  </span>
                  <div className="bg-subtle h-px grow" />
                </div>

                {/* Generation is a job, exactly as in a work item: it streams its
                    progress and only accepted sections reach the page. */}
                <TemplateGenerationPanel
                  workspaceSlug={workspaceSlug}
                  projectId={projectId ?? ""}
                  templateId={template?.id ?? ""}
                  templateName={template?.name}
                  targetKind="page"
                  onClose={onClose}
                  onAccept={({ run, useGenerated, discarded }) => {
                    const editor = getEditorRef();
                    if (!editor) return;
                    // Merge into the page in one write, never replacing it.
                    const current = editor.getDocument().html ?? "";
                    const html = mergeGeneratedSections(current, run, template?.id ?? "", useGenerated, discarded);
                    if (html) editor.setEditorValue(html);
                  }}
                />
              </>
            )}
          </div>
        </DialogMain>
      </DialogContent>
    </Dialog>
  );
});
