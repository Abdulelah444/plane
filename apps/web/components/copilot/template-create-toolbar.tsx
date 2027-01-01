/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useRef, useState } from "react";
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
import { TemplateGenerationService, TemplateService } from "@plane/services";
import type { TProjectTemplate, TProjectTemplateKind } from "@plane/types";
import { useTranslation } from "@plane/i18n";
// local imports
import { TemplateGenerationPanel } from "./template-generation-panel";
import { mergeGeneratedSections, templateSectionsToHtml } from "./template-section-html";
import { generationTracker } from "@/store/generation-tracker.store";

const templateService = new TemplateService();
const generationService = new TemplateGenerationService();

const isUntouched = (html: string | undefined): boolean => !html || html === "" || html === "<p></p>";

type Props = {
  workspaceSlug: string;
  projectId: string | null;
  kind: TProjectTemplateKind;
  /** The work item id, empty for a new, unsaved item. */
  targetId?: string;
  /** The current description HTML, to decide replace vs append. */
  currentHtml: string | undefined;
  /** The live editor HTML at Accept time (the user may have typed since mount). */
  getCurrentHtml: () => string;
  /** The live title, kept as a draft for a run on a new, unsaved item. */
  getCurrentTitle?: () => string;
  /** Auto-select and apply the default template when a new item opens. */
  autoApply?: boolean;
  /** Called with the final HTML to write into the description. */
  onApply: (html: string) => void;
  /**
   * Restore the typed draft (title and description) of a reopened run for a new,
   * unsaved item, so Accept has somewhere to land.
   */
  onRestoreDraft?: (draft: { title: string; html: string }) => void;
};

export const TemplateCreateToolbar = observer(function TemplateCreateToolbar(props: Props) {
  const {
    workspaceSlug,
    projectId,
    kind,
    targetId,
    currentHtml,
    getCurrentHtml,
    getCurrentTitle,
    autoApply = false,
    onApply,
    onRestoreDraft,
  } = props;
  const { t } = useTranslation();
  const key = projectId ? `PROJECT_TEMPLATES_${workspaceSlug}_${projectId}_${kind}` : null;
  const { data } = useSWR(key, () =>
    projectId ? templateService.list(workspaceSlug, projectId, kind) : Promise.resolve([] as TProjectTemplate[])
  );

  const [selectedId, setSelectedId] = useState<string>("");
  const [isFilling, setIsFilling] = useState(false);
  // A suggestion waiting for Accept / Discard (fill-from-document result).
  // HTML waiting for Replace / Append / Cancel.
  const [pendingHtml, setPendingHtml] = useState<string | null>(null);
  // The run to reopen when "Fill from document" is pressed (an unfinished or
  // unaccepted run for this target), instead of a blank form.
  const [reopenRunId, setReopenRunId] = useState<string | null>(null);

  const templates = data ?? [];

  const targetKind = targetId ? "issue" : "new_issue";

  // Read the reopen request during render so the observer re-renders when it
  // changes (a click on the indicator asks this host to reopen a run).
  const reopenRequest = generationTracker.reopenRunId;

  // Auto-select and apply the default template once, when the item is new and
  // the description is still untouched.
  const autoApplied = useRef(false);
  useEffect(() => {
    if (!autoApply || autoApplied.current || selectedId) return;
    const defaultTemplate = templates.find((candidate) => candidate.is_default);
    if (!defaultTemplate || !isUntouched(currentHtml)) return;
    autoApplied.current = true;
    setSelectedId(defaultTemplate.id);
    onApply(templateSectionsToHtml(defaultTemplate));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoApply, templates, selectedId, currentHtml, onApply]);

  // A click on the indicator asks this host to reopen a run: if the run belongs
  // to this target, open the panel on it (and clear the request).
  useEffect(() => {
    const runId = reopenRequest;
    if (!runId || !projectId) return;
    const tracked = generationTracker.find(runId);
    if (!tracked) return;
    // Only this target's runs: a page run is reopened by the page host.
    if (tracked.origin === "page") return;
    generationTracker.clearReopen();
    setSelectedId(tracked.templateId);
    setReopenRunId(runId);
    setIsFilling(true);
    // A run for a new, unsaved item keeps the typed draft: put it back into the
    // create dialog (title and editor) so Accept lands in what the person typed.
    if (targetKind === "new_issue" && onRestoreDraft) {
      void generationService
        .fetchRun(workspaceSlug, projectId, tracked.templateId, runId)
        .then((run) => {
          if (run.draft_title || run.draft_html) {
            onRestoreDraft({ title: run.draft_title, html: run.draft_html });
          }
          return run;
        })
        .catch(() => undefined);
    }
  }, [reopenRequest, projectId, targetKind, workspaceSlug, onRestoreDraft]);

  const apply = (html: string) => {
    if (isUntouched(currentHtml)) {
      onApply(html);
      return;
    }
    setPendingHtml(html);
  };

  const commit = (mode: "replace" | "append") => {
    if (pendingHtml === null) return;
    onApply(mode === "replace" ? pendingHtml : `${currentHtml}${pendingHtml}`);
    setPendingHtml(null);
  };

  const handleSelect = (id: string) => {
    setSelectedId(id);
    if (!id) return;
    const template = templates.find((candidate) => candidate.id === id);
    if (template) apply(templateSectionsToHtml(template));
  };

  return (
    <div className="flex flex-col gap-2 rounded-md border border-subtle bg-layer-1/40 p-2">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-caption-sm-regular text-tertiary">{t("copilot.template_generation.template")}</span>
        <select
          className="h-8 min-w-40 rounded-sm border border-subtle bg-layer-2 px-2 text-body-sm-regular text-primary outline-none"
          value={selectedId}
          onChange={(e) => handleSelect(e.target.value)}
        >
          <option value="">{t("copilot.template_generation.blank")}</option>
          {templates.map((template) => (
            <option key={template.id} value={template.id}>
              {template.name}
            </option>
          ))}
        </select>
        {selectedId && (
          <Button
            variant="secondary"
            size="md"
            stretch="auto"
            label={
              isFilling ? t("copilot.template_generation.close") : t("copilot.template_generation.fill_from_document")
            }
            onClick={() => {
              if (isFilling) {
                setIsFilling(false);
                setReopenRunId(null);
                return;
              }
              // Opening "Fill from document" on a saved work item or page with an
              // unfinished or unaccepted run shows that run, not a blank form. A
              // new, unsaved item has no stable identity, so its run is reopened
              // through the indicator instead.
              if (projectId && targetId) {
                void generationService
                  .list(workspaceSlug, projectId, selectedId, targetKind, targetId)
                  .then((runs) => {
                    setReopenRunId(runs[0]?.id ?? null);
                    setIsFilling(true);
                    return runs;
                  })
                  .catch(() => {
                    setReopenRunId(null);
                    setIsFilling(true);
                  });
              } else {
                setIsFilling(true);
              }
            }}
          />
        )}
      </div>

      {isFilling && selectedId && (
        <TemplateGenerationPanel
          workspaceSlug={workspaceSlug}
          projectId={projectId ?? ""}
          templateId={selectedId}
          templateName={templates.find((candidate) => candidate.id === selectedId)?.name}
          targetKind={targetKind}
          targetId={targetId}
          initialRunId={reopenRunId ?? undefined}
          getDraft={
            targetKind === "new_issue"
              ? () => ({ title: getCurrentTitle?.() ?? "", html: getCurrentHtml() })
              : undefined
          }
          onClose={() => {
            setIsFilling(false);
            setReopenRunId(null);
          }}
          onAccept={({ run, useGenerated, discarded }) => {
            // Merge into the live description in one write: free text stays on
            // top, typed sections keep their text unless replaced, discarded and
            // failed sections stay as empty sections. Never replaces the document.
            const template = templates.find((candidate) => candidate.id === selectedId);
            const html = mergeGeneratedSections(getCurrentHtml(), run, template?.id ?? "", useGenerated, discarded);
            if (html) onApply(html);
          }}
        />
      )}

      {/* Replace / Append / Cancel decision for a non-empty description. */}
      <Dialog
        open={pendingHtml !== null}
        onOpenChange={(open) => {
          if (!open) setPendingHtml(null);
        }}
      >
        <DialogContent size="md">
          <DialogMain>
            <DialogHeader>
              <DialogHeading>
                <DialogTitle>{t("copilot.template_generation.apply_template")}</DialogTitle>
              </DialogHeading>
            </DialogHeader>
            <div className="flex flex-col gap-3 px-4 pb-4">
              <p className="text-body-sm-regular text-tertiary">
                {t("copilot.template_generation.apply_template_body")}
              </p>
              <div className="flex items-center gap-2">
                <Button
                  variant="primary"
                  size="md"
                  stretch="auto"
                  label={t("copilot.template_generation.replace")}
                  onClick={() => commit("replace")}
                />
                <Button
                  variant="secondary"
                  size="md"
                  stretch="auto"
                  label={t("copilot.template_generation.append")}
                  onClick={() => commit("append")}
                />
                <Button
                  variant="secondary"
                  size="md"
                  stretch="auto"
                  label={t("copilot.template_generation.cancel")}
                  onClick={() => setPendingHtml(null)}
                />
              </div>
            </div>
          </DialogMain>
        </DialogContent>
      </Dialog>
    </div>
  );
});
