/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import { observer } from "mobx-react";
import useSWR from "swr";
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
import { DocumentationOutline } from "@makeplane/propel/icons";
import { useTranslation } from "@plane/i18n";
import { TemplateService } from "@plane/services";
import type { TProjectTemplate, TProjectTemplateKind } from "@plane/types";
// local imports
import { TemplateGenerationPanel } from "./template-generation-panel";
import { mergeGeneratedSections } from "./template-section-html";

const templateService = new TemplateService();

type Props = {
  workspaceSlug: string;
  projectId: string;
  /** Which templates to offer; work items use "task", pages use "page". */
  kind: TProjectTemplateKind;
  /** The generation target: a saved work item or page. */
  targetKind: "issue" | "page";
  targetId: string;
  /** The live document HTML at Accept time, to merge into. */
  getCurrentHtml: () => string;
  /** Called with the merged HTML to write into the document. */
  onApply: (html: string) => void;
  /** The button label, so the host can name its entry point. */
  label?: string;
  /** Controlled open state, for a host that opens the dialog itself (a slash command). */
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
};

/**
 * The one "Fill from document" entry: a button that opens a template picker and
 * then the generation window, used by the work item detail page and the page
 * editor. Generation is a background job; only accepted sections reach the
 * document, merged in a single write.
 */
export const FillFromDocument = observer(function FillFromDocument(props: Props) {
  const {
    workspaceSlug,
    projectId,
    kind,
    targetKind,
    targetId,
    getCurrentHtml,
    onApply,
    label,
    open: controlledOpen,
    onOpenChange,
  } = props;
  const { t } = useTranslation();
  const [internalOpen, setInternalOpen] = useState(false);
  const [templateId, setTemplateId] = useState<string | null>(null);

  const open = controlledOpen ?? internalOpen;
  const setOpen = (next: boolean) => {
    if (onOpenChange) onOpenChange(next);
    else setInternalOpen(next);
  };

  const key = `PROJECT_TEMPLATES_${workspaceSlug}_${projectId}_${kind}`;
  const { data } = useSWR(open && projectId ? key : null, () => templateService.list(workspaceSlug, projectId, kind));
  const templates = data ?? [];
  const template = templates.find((candidate) => candidate.id === templateId) ?? null;

  return (
    <>
      {controlledOpen === undefined && (
        <Button
          variant="secondary"
          size="sm"
          stretch="auto"
          label={label ?? t("copilot.template_generation.fill_from_document")}
          onClick={() => setOpen(true)}
        />
      )}

      <Dialog
        open={open}
        onOpenChange={(next) => {
          if (!next) {
            setOpen(false);
            setTemplateId(null);
          }
        }}
      >
        <DialogContent size="lg">
          <DialogMain>
            <DialogHeader>
              <DialogHeading>
                <DialogTitle>{t("copilot.template_generation.fill_from_document")}</DialogTitle>
              </DialogHeading>
            </DialogHeader>

            {!template ? (
              <div className="flex max-h-80 flex-col gap-1 overflow-y-auto px-4 pb-4">
                {templates.length === 0 ? (
                  <p className="py-6 text-center text-body-sm-regular text-tertiary">
                    {t("copilot.template_generation.no_templates")}
                  </p>
                ) : (
                  templates.map((candidate: TProjectTemplate) => (
                    <button
                      key={candidate.id}
                      type="button"
                      className="flex items-start gap-2.5 rounded-md px-2 py-2 text-left hover:bg-layer-1"
                      onClick={() => setTemplateId(candidate.id)}
                    >
                      <DocumentationOutline className="mt-0.5 size-4 shrink-0 text-accent-primary" />
                      <span className="flex min-w-0 flex-col gap-0.5">
                        <span className="truncate text-body-sm-medium text-primary">
                          {candidate.name}
                          {candidate.is_default && (
                            <span className="ml-2 text-caption-sm-regular text-tertiary">
                              {t("copilot.template_generation.default")}
                            </span>
                          )}
                        </span>
                        <span className="truncate text-caption-sm-regular text-tertiary">
                          {candidate.sections.map((section) => section.heading).join(" · ") ||
                            t("copilot.template_generation.no_sections")}
                        </span>
                      </span>
                    </button>
                  ))
                )}
              </div>
            ) : (
              <div className="flex flex-col gap-3 px-4 pb-4">
                <TemplateGenerationPanel
                  workspaceSlug={workspaceSlug}
                  projectId={projectId}
                  templateId={template.id}
                  templateName={template.name}
                  targetKind={targetKind}
                  targetId={targetId}
                  onClose={() => {
                    setOpen(false);
                    setTemplateId(null);
                  }}
                  onAccept={({ run, useGenerated, discarded }) => {
                    const html = mergeGeneratedSections(getCurrentHtml(), run, template.id, useGenerated, discarded);
                    if (html) onApply(html);
                  }}
                />
              </div>
            )}
          </DialogMain>
        </DialogContent>
      </Dialog>
    </>
  );
});
