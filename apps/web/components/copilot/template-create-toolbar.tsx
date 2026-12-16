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
import { setToast } from "@plane/blocks/toast";
import { TemplateService } from "@plane/services";
import type { TProjectTemplate, TProjectTemplateKind } from "@plane/types";
// local imports
import { escapeAttr, escapeHtml, templateSectionsToHtml } from "./template-section-html";

const templateService = new TemplateService();

const isUntouched = (html: string | undefined): boolean => !html || html === "" || html === "<p></p>";

type Props = {
  workspaceSlug: string;
  projectId: string | null;
  kind: TProjectTemplateKind;
  /** The current description HTML, to decide replace vs append. */
  currentHtml: string | undefined;
  /** Auto-select and apply the default template when a new item opens. */
  autoApply?: boolean;
  /** Called with the final HTML to write into the description. */
  onApply: (html: string) => void;
};

export const TemplateCreateToolbar = observer(function TemplateCreateToolbar(props: Props) {
  const { workspaceSlug, projectId, kind, currentHtml, autoApply = false, onApply } = props;
  const key = projectId ? `PROJECT_TEMPLATES_${workspaceSlug}_${projectId}_${kind}` : null;
  const { data } = useSWR(key, () =>
    projectId ? templateService.list(workspaceSlug, projectId, kind) : Promise.resolve([] as TProjectTemplate[])
  );

  const [selectedId, setSelectedId] = useState<string>("");
  const [isFilling, setIsFilling] = useState(false);
  const [source, setSource] = useState("");
  const [isGenerating, setIsGenerating] = useState(false);
  // A suggestion waiting for Accept / Discard (fill-from-document result).
  const [suggestion, setSuggestion] = useState<string | null>(null);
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

  const handleFill = async () => {
    if (!selectedId || !source.trim()) return;
    setIsGenerating(true);
    try {
      const result = await templateService.generate(workspaceSlug, projectId ?? "", selectedId, { source });
      const template = templates.find((candidate) => candidate.id === selectedId);
      const keyByHeading = new Map(template?.sections.map((section) => [section.heading, section.key]) ?? []);
      const generatedHtml = result.sections
        .filter((section) => !section.error)
        .map((section) => {
          const sectionId = keyByHeading.get(section.heading) || section.heading;
          return (
            `<section data-template-section="true" data-template-id="${template ? escapeAttr(template.id) : ""}" ` +
            `data-section-id="${escapeAttr(String(sectionId))}" data-status="filled">` +
            `<h2>${escapeHtml(section.heading)}</h2>${section.html || "<p></p>"}</section>`
          );
        })
        .join("");
      const failed = result.sections.filter((section) => section.error);
      if (failed.length > 0) {
        setToast({ type: "error", title: "Some sections failed", message: failed.map((s) => s.heading).join(", ") });
      }
      // Show as a suggestion; nothing is written until the user accepts.
      setSuggestion(generatedHtml);
    } catch (caught) {
      const message =
        typeof caught === "object" && caught && "error" in caught
          ? String((caught as { error: unknown }).error)
          : "Generation failed.";
      setToast({ type: "error", title: "Error", message });
    } finally {
      setIsGenerating(false);
    }
  };

  const acceptSuggestion = () => {
    if (suggestion === null) return;
    apply(suggestion);
    setSuggestion(null);
    setIsFilling(false);
    setSource("");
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

      {isFilling && (
        <div className="flex flex-col gap-2">
          <textarea
            className="font-mono min-h-32 w-full rounded-sm border border-subtle bg-layer-2 p-2 text-body-sm-regular text-primary outline-none focus:border-accent-strong"
            placeholder="Paste a spec, or upload a document…"
            value={source}
            onChange={(e) => setSource(e.target.value)}
          />
          <div className="flex items-center gap-2">
            <label className="cursor-pointer rounded-sm border border-subtle px-2 py-1 text-caption-sm-regular text-secondary hover:bg-layer-1">
              Upload
              <input
                type="file"
                accept=".txt,.md,.markdown,.html,.htm"
                className="hidden"
                onChange={async (e) => {
                  const file = e.target.files?.[0];
                  if (file) setSource(await file.text());
                }}
              />
            </label>
            <Button
              variant="primary"
              size="md"
              stretch="auto"
              label={isGenerating ? "Generating…" : "Generate"}
              loading={isGenerating}
              disabled={!source.trim()}
              onClick={() => void handleFill()}
            />
          </div>
          {suggestion !== null && (
            <div className="flex flex-col gap-2 rounded-md border border-accent-subtle bg-accent-subtle/30 p-2">
              <span className="text-caption-sm-regular text-secondary">
                Generated a draft — review it, then accept to replace/append, or discard.
              </span>
              <div className="flex items-center gap-2">
                <Button variant="primary" size="md" stretch="auto" label="Accept" onClick={acceptSuggestion} />
                <Button
                  variant="secondary"
                  size="md"
                  stretch="auto"
                  label="Discard"
                  onClick={() => {
                    setSuggestion(null);
                    setSource("");
                    setIsFilling(false);
                  }}
                />
              </div>
            </div>
          )}
        </div>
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
