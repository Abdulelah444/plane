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
import { setToast } from "@plane/blocks/toast";
import { TemplateService } from "@plane/services";
import type { TProjectTemplate, TProjectTemplateKind } from "@plane/types";
// local imports
import { escapeHtml, templateSectionsToHtml } from "./template-section-html";

const templateService = new TemplateService();

const isUntouched = (html: string | undefined): boolean => !html || html === "" || html === "<p></p>";

type Props = {
  workspaceSlug: string;
  projectId: string | null;
  kind: TProjectTemplateKind;
  /** The current description HTML, to decide replace vs append. */
  currentHtml: string | undefined;
  /** Called with the final HTML to write into the description. */
  onApply: (html: string) => void;
};

export const TemplateCreateToolbar = observer(function TemplateCreateToolbar(props: Props) {
  const { workspaceSlug, projectId, kind, currentHtml, onApply } = props;
  const key = projectId ? `PROJECT_TEMPLATES_${workspaceSlug}_${projectId}_${kind}` : null;
  const { data } = useSWR(key, () =>
    projectId ? templateService.list(workspaceSlug, projectId, kind) : Promise.resolve([] as TProjectTemplate[])
  );

  const [selectedId, setSelectedId] = useState<string>("");
  const [isFilling, setIsFilling] = useState(false);
  const [source, setSource] = useState("");
  const [isGenerating, setIsGenerating] = useState(false);

  const templates = data ?? [];

  const apply = (html: string) => {
    if (isUntouched(currentHtml)) {
      onApply(html);
      return;
    }
    const replace = window.confirm(
      "The description already has content. OK to replace it, or Cancel to keep it and append the sections after it?"
    );
    onApply(replace ? html : `${currentHtml}${html}`);
  };

  const handleSelect = (id: string) => {
    setSelectedId(id);
    if (!id) return;
    const template = templates.find((candidate) => candidate.id === id);
    if (template) apply(templateSectionsToHtml(template.sections));
  };

  const handleFill = async () => {
    if (!selectedId || !source.trim()) return;
    setIsGenerating(true);
    try {
      const result = await templateService.generate(workspaceSlug, projectId ?? "", selectedId, { source });
      // Each generated section is a heading plus the server-rendered body HTML.
      const generatedHtml = result.sections
        .filter((section) => !section.error)
        .map((section) => `<h2>${escapeHtml(section.heading)}</h2>${section.html || "<p></p>"}`)
        .join("");

      const failed = result.sections.filter((section) => section.error);
      if (failed.length > 0) {
        setToast({ type: "error", title: "Some sections failed", message: failed.map((s) => s.heading).join(", ") });
      }
      apply(generatedHtml);
      setIsFilling(false);
      setSource("");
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
        </div>
      )}
    </div>
  );
});
