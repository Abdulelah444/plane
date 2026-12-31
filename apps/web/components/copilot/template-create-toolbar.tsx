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
import { TemplateService } from "@plane/services";
import type { TProjectTemplate, TProjectTemplateKind } from "@plane/types";
// local imports
import { TemplateGenerationPanel } from "./template-generation-panel";
import { mergeGeneratedSections, templateSectionsToHtml } from "./template-section-html";

const templateService = new TemplateService();

const isUntouched = (html: string | undefined): boolean => !html || html === "" || html === "<p></p>";

type Props = {
  workspaceSlug: string;
  projectId: string | null;
  kind: TProjectTemplateKind;
  /** The current description HTML, to decide replace vs append. */
  currentHtml: string | undefined;
  /** The live editor HTML at Accept time (the user may have typed since mount). */
  getCurrentHtml: () => string;
  /** Auto-select and apply the default template when a new item opens. */
  autoApply?: boolean;
  /** Called with the final HTML to write into the description. */
  onApply: (html: string) => void;
};

export const TemplateCreateToolbar = observer(function TemplateCreateToolbar(props: Props) {
  const { workspaceSlug, projectId, kind, currentHtml, getCurrentHtml, autoApply = false, onApply } = props;
  const key = projectId ? `PROJECT_TEMPLATES_${workspaceSlug}_${projectId}_${kind}` : null;
  const { data } = useSWR(key, () =>
    projectId ? templateService.list(workspaceSlug, projectId, kind) : Promise.resolve([] as TProjectTemplate[])
  );

  const [selectedId, setSelectedId] = useState<string>("");
  const [isFilling, setIsFilling] = useState(false);
  // A suggestion waiting for Accept / Discard (fill-from-document result).
  // HTML waiting for Replace / Append / Cancel.
  const [pendingHtml, setPendingHtml] = useState<string | null>(null);

  const templates = data ?? [];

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
        <span className="text-caption-sm-regular text-tertiary">Template</span>
        <select
          className="h-8 min-w-40 rounded-sm border border-subtle bg-layer-2 px-2 text-body-sm-regular text-primary outline-none"
          value={selectedId}
          onChange={(e) => handleSelect(e.target.value)}
        >
          <option value="">Blank</option>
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
            label={isFilling ? "Close" : "Fill from document"}
            onClick={() => setIsFilling((value) => !value)}
          />
        )}
      </div>

      {isFilling && selectedId && (
        <TemplateGenerationPanel
          workspaceSlug={workspaceSlug}
          projectId={projectId ?? ""}
          templateId={selectedId}
          templateName={templates.find((candidate) => candidate.id === selectedId)?.name}
          onClose={() => setIsFilling(false)}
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
                <DialogTitle>Apply template</DialogTitle>
              </DialogHeading>
            </DialogHeader>
            <div className="flex flex-col gap-3 px-4 pb-4">
              <p className="text-body-sm-regular text-tertiary">
                The description already has content. How should the template sections be added?
              </p>
              <div className="flex items-center gap-2">
                <Button variant="primary" size="md" stretch="auto" label="Replace" onClick={() => commit("replace")} />
                <Button variant="secondary" size="md" stretch="auto" label="Append" onClick={() => commit("append")} />
                <Button
                  variant="secondary"
                  size="md"
                  stretch="auto"
                  label="Cancel"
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
