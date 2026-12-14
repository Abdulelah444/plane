/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useMemo, useState } from "react";
import { observer } from "mobx-react";
import useSWR from "swr";
// plane imports
import { Button } from "@makeplane/propel/components/button";
import { InputField } from "@makeplane/propel/components/input-field";
import { setToast } from "@plane/blocks/toast";
import { AICopilotService } from "@plane/services";
import type { TAIGeneratedSection, TAISectionTemplate, TProjectAISettings } from "@plane/types";
import { cn } from "@plane/utils";

const copilotService = new AICopilotService();

const TARGET_OPTIONS: { value: TAISectionTemplate["target"]; label: string }[] = [
  { value: "task", label: "Work item" },
  { value: "module", label: "Module" },
  { value: "page", label: "Page" },
];

const newSection = (order: number): TAISectionTemplate => ({
  key: `section-${Date.now()}-${order}`,
  name: "",
  prompt: "",
  order,
  target: "task",
  enabled: true,
});

/** Rewrites `order` so it is always 0..n-1 in list order. */
const normalizeOrder = (sections: TAISectionTemplate[]): TAISectionTemplate[] =>
  sections.map((section, index) => ({ ...section, order: index }));

type Props = {
  workspaceSlug: string;
  projectId: string;
  isAdmin: boolean;
};

export const ProjectAISettingsForm = observer(function ProjectAISettingsForm(props: Props) {
  const { workspaceSlug, projectId, isAdmin } = props;
  const settingsKey = `PROJECT_AI_SETTINGS_${workspaceSlug}_${projectId}`;
  const { data, mutate, isLoading } = useSWR(settingsKey, () =>
    copilotService.getProjectAISettings(workspaceSlug, projectId)
  );

  const [draft, setDraft] = useState<TAISectionTemplate[] | null>(null);
  const [isSaving, setIsSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Generation flow
  const [source, setSource] = useState("");
  const [isGenerating, setIsGenerating] = useState(false);
  const [generated, setGenerated] = useState<TAIGeneratedSection[] | null>(null);
  const [sourceTruncated, setSourceTruncated] = useState(false);

  const sections = useMemo(() => draft ?? data?.sections ?? [], [draft, data]);
  const isDirty = draft !== null;

  const updateSections = (next: TAISectionTemplate[]) => setDraft(normalizeOrder(next));

  const updateSection = (index: number, patch: Partial<TAISectionTemplate>) =>
    updateSections(sections.map((section, current) => (current === index ? { ...section, ...patch } : section)));

  const move = (index: number, direction: -1 | 1) => {
    const target = index + direction;
    if (target < 0 || target >= sections.length) return;
    const next = [...sections];
    [next[index], next[target]] = [next[target], next[index]];
    updateSections(next);
  };

  const remove = (index: number) => updateSections(sections.filter((_, current) => current !== index));

  const add = () => updateSections([...sections, newSection(sections.length)]);

  const handleSave = async () => {
    setError(null);
    // Blank sections are almost always a half-finished row; reject with a
    // pointer rather than saving something the generator cannot use.
    const incomplete = sections.findIndex((section) => !section.name.trim() || !section.prompt.trim());
    if (incomplete !== -1) {
      setError(`Section ${incomplete + 1} needs a name and a prompt.`);
      return;
    }

    setIsSaving(true);
    try {
      const payload: TProjectAISettings = { sections: normalizeOrder(sections) };
      await copilotService.updateProjectAISettings(workspaceSlug, projectId, payload);
      await mutate(payload, { revalidate: false });
      setDraft(null);
      setToast({ type: "success", title: "Saved", message: "Section template saved." });
    } catch (caught) {
      setError(typeof caught === "object" && caught ? JSON.stringify(caught) : "Could not save the template.");
    } finally {
      setIsSaving(false);
    }
  };

  const handleGenerate = async () => {
    if (!source.trim()) {
      setError("Paste or upload a document first.");
      return;
    }
    setIsGenerating(true);
    setError(null);
    try {
      const keys = sections.filter((section) => section.enabled).map((section) => section.key);
      const result = await copilotService.generateSections(workspaceSlug, projectId, {
        source,
        section_keys: keys,
        include_html: true,
        include_json: false,
      });
      setGenerated(result.sections);
      setSourceTruncated(result.source_truncated);
    } catch (caught) {
      const message =
        typeof caught === "object" && caught && "error" in caught ? String((caught as { error: string }).error) : null;
      setError(message || "Section generation failed.");
    } finally {
      setIsGenerating(false);
    }
  };

  const handleUpload = async (file: File) => {
    // Text, Markdown and HTML only: no server-side PDF/docx parsing, and the
    // generator is told to treat the input as a document body.
    if (!/\.(txt|md|markdown|html|htm)$/i.test(file.name)) {
      setError("Upload a .txt, .md or .html file. Paste anything else as text.");
      return;
    }
    setSource(await file.text());
  };

  if (isLoading) return <div className="py-6 text-body-sm-regular text-tertiary">Loading settings…</div>;

  return (
    <div className="flex flex-col gap-8">
      <div className="flex flex-col gap-3">
        <div className="flex flex-col gap-1">
          <h3 className="text-h6-medium text-primary">Document sections</h3>
          <p className="text-body-sm-regular text-tertiary">
            Define the sections every generated document should have. Each section is generated with its own
            instructions, so the copilot writes &ldquo;API design&rdquo; differently from &ldquo;Open questions&rdquo;.
          </p>
        </div>

        {sections.length === 0 && (
          <div className="rounded-md border border-dashed border-subtle p-6 text-body-sm-regular text-tertiary">
            No sections yet. Add one to build your template.
          </div>
        )}

        <div className="flex flex-col gap-3">
          {sections.map((section, index) => (
            <div key={section.key} className="flex flex-col gap-3 rounded-md border border-subtle p-4">
              <div className="flex flex-col gap-3 sm:flex-row sm:items-end">
                <div className="grow">
                  <InputField
                    label={`Section ${index + 1}`}
                    placeholder="What it is"
                    value={section.name}
                    onChange={(e) => updateSection(index, { name: e.target.value })}
                    orientation="vertical"
                    size="lg"
                  />
                </div>
                <div className="flex flex-col gap-1">
                  <label className="text-caption-md-medium text-secondary" htmlFor={`target-${section.key}`}>
                    Applies to
                  </label>
                  <select
                    id={`target-${section.key}`}
                    className="h-9 rounded-sm border border-subtle bg-layer-2 px-2 text-body-sm-regular text-primary outline-none"
                    value={section.target}
                    onChange={(e) => updateSection(index, { target: e.target.value as TAISectionTemplate["target"] })}
                  >
                    {TARGET_OPTIONS.map((option) => (
                      <option key={option.value} value={option.value}>
                        {option.label}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              <div className="flex flex-col gap-1">
                <label className="text-caption-md-medium text-secondary" htmlFor={`prompt-${section.key}`}>
                  Instructions for this section
                </label>
                <textarea
                  id={`prompt-${section.key}`}
                  className="min-h-24 w-full rounded-sm border border-subtle bg-layer-2 p-2 text-body-sm-regular text-primary outline-none focus:border-accent-strong"
                  placeholder="Describe the public surface of each endpoint: path, method, payload and errors. Include a table of endpoints."
                  value={section.prompt}
                  onChange={(e) => updateSection(index, { prompt: e.target.value })}
                />
              </div>

              <div className="flex items-center justify-between gap-2">
                <label className="flex items-center gap-2 text-body-sm-regular text-secondary">
                  <input
                    type="checkbox"
                    checked={section.enabled}
                    onChange={(e) => updateSection(index, { enabled: e.target.checked })}
                  />
                  Enabled
                </label>
                <div className="flex items-center gap-1">
                  <Button
                    variant="secondary"
                    size="md"
                    stretch="auto"
                    label="↑"
                    onClick={() => move(index, -1)}
                    disabled={index === 0}
                  />
                  <Button
                    variant="secondary"
                    size="md"
                    stretch="auto"
                    label="↓"
                    onClick={() => move(index, 1)}
                    disabled={index === sections.length - 1}
                  />
                  <Button variant="secondary" size="md" stretch="auto" label="Remove" onClick={() => remove(index)} />
                </div>
              </div>
            </div>
          ))}
        </div>

        {isAdmin && (
          <div className="flex items-center gap-2">
            <Button variant="secondary" size="md" stretch="auto" label="Add section" onClick={add} />
            {isDirty && (
              <>
                <Button
                  variant="primary"
                  size="md"
                  stretch="auto"
                  label="Save template"
                  onClick={handleSave}
                  loading={isSaving}
                />
                <Button variant="secondary" size="md" stretch="auto" label="Discard" onClick={() => setDraft(null)} />
              </>
            )}
          </div>
        )}
        {!isAdmin && (
          <p className="text-caption-sm-regular text-tertiary">Only project admins can edit the template.</p>
        )}

        {error && <p className="text-body-sm-regular text-danger-primary">{error}</p>}
      </div>

      <div className="flex flex-col gap-3 border-t border-subtle pt-6">
        <div className="flex flex-col gap-1">
          <h3 className="text-h6-medium text-primary">Try it on a document</h3>
          <p className="text-body-sm-regular text-tertiary">
            Paste a spec, or upload a .txt, .md or .html file, to see what each section would contain.
          </p>
        </div>

        <textarea
          className="font-mono min-h-40 w-full rounded-sm border border-subtle bg-layer-2 p-2 text-body-sm-regular text-primary outline-none focus:border-accent-strong"
          placeholder="Paste a document here…"
          value={source}
          onChange={(e) => setSource(e.target.value)}
        />

        <div className="flex flex-wrap items-center gap-2">
          <label className="cursor-pointer rounded-sm border border-subtle px-3 py-1.5 text-body-sm-regular text-secondary hover:bg-layer-1">
            Upload file
            <input
              type="file"
              accept=".txt,.md,.markdown,.html,.htm"
              className="hidden"
              onChange={(e) => {
                const file = e.target.files?.[0];
                if (file) void handleUpload(file);
              }}
            />
          </label>
          <Button
            variant="primary"
            size="md"
            stretch="auto"
            label="Generate preview"
            onClick={handleGenerate}
            loading={isGenerating}
            disabled={sections.length === 0}
          />
        </div>

        {sourceTruncated && (
          <p className="text-caption-sm-regular text-warning-primary">
            The document was long, so it was summarized before generating. Check the preview for detail loss.
          </p>
        )}

        {generated && (
          <div className="flex flex-col gap-3">
            {generated.map((section) => (
              <div key={section.key} className="rounded-md border border-subtle p-4">
                <div className="mb-2 flex items-center justify-between">
                  <span className="text-body-sm-medium text-primary">{section.name}</span>
                  <span
                    className={cn("text-caption-sm-regular", section.error ? "text-danger-primary" : "text-tertiary")}
                  >
                    {section.error ? "Failed" : `${section.markdown.split(/\s+/).filter(Boolean).length} words`}
                  </span>
                </div>
                <div className="text-body-sm-regular whitespace-pre-wrap text-secondary">
                  {section.error ?? section.markdown}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
});
