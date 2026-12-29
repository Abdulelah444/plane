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
import { InputField } from "@makeplane/propel/components/input-field";
import { setToast } from "@plane/blocks/toast";
import { TemplateService } from "@plane/services";
import type {
  TProjectTemplate,
  TProjectTemplateInput,
  TProjectTemplateKind,
  TProjectTemplateSection,
} from "@plane/types";
// local imports
import { TemplateBlockBuilder } from "./template-block-builder";
import { TemplateRuleEditor } from "./template-rule-editor";
import { assignSectionKeys, errorMessage, slugify, type TFormatBlock, type TTemplateRule } from "./template-format";
import { StarterTemplates } from "./starter-templates";
import { TemplateImportExport, exportTemplate } from "./template-import-export";
// hooks
import { useCopilotContext } from "@/hooks/store/use-copilot-context";

const templateService = new TemplateService();

let sectionSeq = 0;
const newSection = (order: number): TProjectTemplateSection => ({
  id: `new-${++sectionSeq}`,
  key: "",
  heading: "",
  prompt: "",
  placeholder: "",
  blocks: [],
  source: "generated",
  order,
});

const emptyTemplate = (): TProjectTemplateInput => ({
  name: "",
  kind: "task",
  is_default: false,
  description: "",
  rules: "",
  sections: [newSection(0)],
});

const PLACEHOLDER_LIMIT = 140;

const fieldClass =
  "w-full rounded-sm border border-subtle bg-layer-2 px-2 py-1.5 text-body-sm-regular text-primary outline-none focus:border-accent-strong";

type Props = {
  workspaceSlug: string;
  projectId: string;
  isAdmin: boolean;
};

export const TemplatesSettingsForm = observer(function TemplatesSettingsForm(props: Props) {
  const { workspaceSlug, projectId, isAdmin } = props;
  const key = `PROJECT_TEMPLATES_${workspaceSlug}_${projectId}`;
  const { data, mutate, isLoading } = useSWR(key, () => templateService.list(workspaceSlug, projectId));

  const [editing, setEditing] = useState<TProjectTemplateInput | null>(null);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [isSaving, setIsSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const templates = data ?? [];
  // register the Templates settings page as a copilot screen-context layer.
  useCopilotContext({
    type: "templates",
    id: projectId,
    title: "Templates",
    template_count: templates.length,
    is_default: templates.some((template) => template.is_default),
  });

  const updateSection = (index: number, patch: Partial<TProjectTemplateSection>) => {
    setEditing((prev) =>
      prev
        ? {
            ...prev,
            sections: prev.sections.map((section, i) => {
              if (i !== index) return section;
              const next = { ...section, ...patch };
              // A new section gets its stable key as soon as it has a heading, so
              // refs to it resolve while editing rather than only after save.
              if (!next.key && next.heading.trim()) next.key = slugify(next.heading);
              return next;
            }),
          }
        : prev
    );
  };

  const moveSection = (index: number, direction: -1 | 1) => {
    setEditing((prev) => {
      if (!prev) return prev;
      const target = index + direction;
      if (target < 0 || target >= prev.sections.length) return prev;
      const sections = [...prev.sections];
      [sections[index], sections[target]] = [sections[target], sections[index]];
      sections.forEach((section, i) => {
        section.order = i;
      });
      return { ...prev, sections };
    });
  };

  const handleSave = async () => {
    if (!editing) return;
    setError(null);
    if (!editing.name.trim()) {
      setError("A template name is required.");
      return;
    }
    // A section with content but no heading would be silently dropped below;
    // refuse it instead so the author's tables and prompts are never lost.
    const headingless = editing.sections.find(
      (section) => !section.heading.trim() && (section.prompt.trim() || (section.blocks ?? []).length > 0)
    );
    if (headingless) {
      setError("A section has content but no heading. Give it a heading, or remove it.");
      return;
    }
    const clean = editing.sections.filter((section) => section.heading.trim());
    if (clean.length === 0) {
      setError("Add at least one section with a heading.");
      return;
    }
    setIsSaving(true);
    try {
      // Keys are derived from headings for any section that lacks one, and
      // de-duplicated so two "Tasks" sections do not collide.
      const keyed = assignSectionKeys(clean);
      const payload: TProjectTemplateInput = {
        name: editing.name.trim(),
        kind: editing.kind,
        is_default: editing.is_default,
        description: (editing.description ?? "").trim(),
        rules: (editing.rules ?? "").trim(),
        sections: keyed.map((section, i) => ({
          key: section.key,
          heading: section.heading.trim(),
          placeholder: (section.placeholder ?? "").slice(0, PLACEHOLDER_LIMIT),
          prompt: section.prompt,
          blocks: section.blocks ?? [],
          source: section.source ?? "generated",
          collector: section.collector ?? "",
          coverage: section.coverage ?? [],
          rules: section.rules ?? [],
          order: i,
        })),
      };
      if (editingId) await templateService.update(workspaceSlug, projectId, editingId, payload);
      else await templateService.create(workspaceSlug, projectId, payload);
      setEditing(null);
      setEditingId(null);
      void mutate();
      setToast({ type: "success", title: "Saved", message: "Template saved." });
    } catch (caught) {
      setError(errorMessage(caught, "Could not save the template."));
    } finally {
      setIsSaving(false);
    }
  };

  const handleDelete = async (template: TProjectTemplate) => {
    if (!window.confirm(`Delete “${template.name}”?`)) return;
    try {
      await templateService.destroy(workspaceSlug, projectId, template.id);
      void mutate();
    } catch (caught) {
      setToast({
        type: "error",
        title: "Could not delete",
        message: errorMessage(caught, "The template was not deleted."),
      });
    }
  };

  const handleDuplicate = async (template: TProjectTemplate) => {
    try {
      await templateService.duplicate(workspaceSlug, projectId, template.id);
      void mutate();
    } catch (caught) {
      setToast({
        type: "error",
        title: "Could not duplicate",
        message: errorMessage(caught, "The template was not duplicated."),
      });
    }
  };

  const handleSetDefault = async (template: TProjectTemplate) => {
    try {
      await templateService.update(workspaceSlug, projectId, template.id, { is_default: true });
      void mutate();
    } catch (caught) {
      setToast({
        type: "error",
        title: "Could not set default",
        message: errorMessage(caught, "The default was not changed."),
      });
    }
  };

  const startEdit = (template: TProjectTemplate) => {
    if (editing && !window.confirm("Discard the changes you are editing?")) return;
    setEditingId(template.id);
    setEditing({
      name: template.name,
      kind: template.kind,
      is_default: template.is_default,
      description: template.description ?? "",
      rules: template.rules ?? "",
      sections: template.sections.map((section) => ({
        ...section,
        blocks: (section.blocks ?? []) as TFormatBlock[],
      })),
    });
  };

  /** Section options offered as `ref` targets: every other section by key, with
   * the column keys a ref can point at (``section.column``). */
  const sectionOptions = (index: number) =>
    (editing?.sections ?? [])
      .map((section, i) => ({ index: i, section }))
      .filter(({ index: i, section }) => i !== index && section.heading.trim())
      .map(({ section }) => ({
        key: section.key || slugify(section.heading),
        heading: section.heading,
        columns: refColumns(section),
      }));

  /** Every section with a heading, for the rule editor's two ends (a rule may
   * point at its own section, so the current one must be offered too). */
  const allSectionOptions = () =>
    (editing?.sections ?? [])
      .filter((section) => section.heading.trim())
      .map((section) => ({ key: section.key || slugify(section.heading), heading: section.heading }));

  /** The column keys a section's table/card blocks declare, for ref targets. */
  const refColumns = (section: TProjectTemplateSection): string[] => {
    const columns: string[] = [];
    for (const block of (section.blocks ?? []) as TFormatBlock[]) {
      for (const column of block.columns ?? []) {
        if (column.key && !columns.includes(column.key)) columns.push(column.key);
      }
      for (const field of block.fields ?? []) {
        if (field.key && !columns.includes(field.key)) columns.push(field.key);
      }
    }
    return columns;
  };

  if (isLoading) return <div className="py-6 text-body-sm-regular text-tertiary">Loading templates…</div>;

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between sm:gap-4">
        <div className="flex min-w-0 flex-col">
          <h3 className="text-h6-medium text-primary">Templates</h3>
          <p className="text-body-sm-regular text-tertiary">
            Reusable document structures for work items and pages. Pick one when creating, or fill the sections with AI
            from a document.
          </p>
        </div>
        {isAdmin && !editing && (
          <div className="flex flex-wrap items-center gap-2 sm:shrink-0">
            <StarterTemplates
              workspaceSlug={workspaceSlug}
              projectId={projectId}
              onAdded={() => void mutate()}
              existingNames={templates.map((template) => template.name)}
            />
            <TemplateImportExport
              workspaceSlug={workspaceSlug}
              projectId={projectId}
              onImported={() => void mutate()}
            />
            <Button
              variant="primary"
              size="md"
              stretch="auto"
              label="New template"
              onClick={() => {
                if (editing && !window.confirm("Discard the changes you are editing?")) return;
                setEditingId(null);
                setEditing(emptyTemplate());
              }}
            />
          </div>
        )}
      </div>

      {editing && (
        <div className="flex flex-col gap-4 rounded-md border border-subtle p-3 sm:p-4">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <InputField
              label="Name"
              value={editing.name}
              onChange={(e) => setEditing({ ...editing, name: e.target.value })}
              orientation="vertical"
              size="lg"
            />
            <div className="flex flex-col gap-1">
              <span className="text-caption-md-medium text-secondary">Kind</span>
              <select
                className="h-9 rounded-sm border border-subtle bg-layer-2 px-2 text-body-sm-regular text-primary outline-none"
                value={editing.kind}
                onChange={(e) => setEditing({ ...editing, kind: e.target.value as TProjectTemplateKind })}
              >
                <option value="task">Work item</option>
                <option value="page">Page</option>
              </select>
            </div>
          </div>

          <InputField
            label="Description"
            placeholder="The ten-part plan for one module."
            value={editing.description ?? ""}
            onChange={(e) => setEditing({ ...editing, description: e.target.value })}
            orientation="vertical"
            size="md"
          />

          <label className="flex flex-col gap-1">
            <span className="text-caption-md-medium text-secondary">Rules</span>
            <span className="text-caption-sm-regular text-tertiary">
              Sent with every section of this template. Write it once.
            </span>
            <textarea
              className="min-h-20 w-full rounded-sm border border-subtle bg-layer-2 p-2 text-body-sm-regular text-primary outline-none focus:border-accent-strong"
              placeholder="Use only the source document. Never invent a decision, tool, name or number…"
              value={editing.rules ?? ""}
              onChange={(e) => setEditing({ ...editing, rules: e.target.value })}
            />
          </label>

          <div className="flex flex-col gap-2">
            <span className="text-caption-md-medium text-secondary">Sections</span>
            {editing.sections.map((section, index) => {
              const placeholderLength = (section.placeholder ?? "").length;
              return (
                <div
                  key={section.id ?? `section-${section.order}`}
                  className="flex flex-col gap-2 rounded-sm border border-subtle p-2 sm:p-3"
                >
                  <div className="flex flex-col gap-2 sm:flex-row sm:items-end">
                    <div className="min-w-0 flex-1">
                      <InputField
                        label={`Heading ${index + 1}`}
                        placeholder="What it is"
                        value={section.heading}
                        onChange={(e) => updateSection(index, { heading: e.target.value })}
                        orientation="vertical"
                        size="md"
                      />
                    </div>
                    <div className="flex shrink-0 items-center gap-1">
                      <Button
                        variant="secondary"
                        size="md"
                        stretch="auto"
                        label="↑"
                        disabled={index === 0}
                        onClick={() => moveSection(index, -1)}
                      />
                      <Button
                        variant="secondary"
                        size="md"
                        stretch="auto"
                        label="↓"
                        disabled={index === editing.sections.length - 1}
                        onClick={() => moveSection(index, 1)}
                      />
                      <Button
                        variant="secondary"
                        size="md"
                        stretch="auto"
                        label="Remove"
                        onClick={() =>
                          setEditing({ ...editing, sections: editing.sections.filter((_, i) => i !== index) })
                        }
                      />
                    </div>
                  </div>

                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    <label className="flex flex-col gap-1">
                      <span className="text-caption-sm-regular text-secondary">Key (stable reference)</span>
                      <input
                        className={fieldClass}
                        placeholder={slugify(section.heading) || "tasks"}
                        value={section.key ?? ""}
                        maxLength={60}
                        onChange={(e) => updateSection(index, { key: e.target.value })}
                      />
                    </label>
                    <label className="flex flex-col gap-1">
                      <span className="text-caption-sm-regular text-secondary">
                        Placeholder ({placeholderLength}/{PLACEHOLDER_LIMIT})
                      </span>
                      <input
                        className={fieldClass}
                        placeholder="Three lines, plain words."
                        value={section.placeholder ?? ""}
                        maxLength={PLACEHOLDER_LIMIT}
                        onChange={(e) => updateSection(index, { placeholder: e.target.value })}
                      />
                    </label>
                  </div>

                  <label className="flex flex-col gap-1">
                    <span className="text-caption-sm-regular text-secondary">AI prompt</span>
                    <textarea
                      className="min-h-16 w-full rounded-sm border border-subtle bg-layer-2 p-2 text-body-sm-regular text-primary outline-none focus:border-accent-strong"
                      placeholder="Instructions the AI follows to write this section…"
                      value={section.prompt}
                      onChange={(e) => updateSection(index, { prompt: e.target.value })}
                    />
                  </label>

                  <TemplateBlockBuilder
                    blocks={(section.blocks ?? []) as TFormatBlock[]}
                    onChange={(blocks) => updateSection(index, { blocks })}
                    sectionOptions={sectionOptions(index)}
                  />

                  <TemplateRuleEditor
                    rules={(section.rules ?? []) as TTemplateRule[]}
                    onChange={(rules) => updateSection(index, { rules })}
                    sections={allSectionOptions()}
                  />
                </div>
              );
            })}
            <div className="flex flex-wrap items-center gap-2">
              <Button
                variant="secondary"
                size="md"
                stretch="auto"
                label="Add section"
                onClick={() =>
                  setEditing({ ...editing, sections: [...editing.sections, newSection(editing.sections.length)] })
                }
              />
              <label className="flex items-center gap-2 text-body-sm-regular text-secondary">
                <input
                  type="checkbox"
                  checked={Boolean(editing.is_default)}
                  onChange={(e) => setEditing({ ...editing, is_default: e.target.checked })}
                />
                Default for this kind
              </label>
            </div>
          </div>

          {error && <p className="text-body-sm-regular text-danger-primary">{error}</p>}

          <div className="flex flex-wrap items-center gap-2">
            <Button
              variant="primary"
              size="md"
              stretch="auto"
              label="Save"
              onClick={() => void handleSave()}
              loading={isSaving}
            />
            <Button
              variant="secondary"
              size="md"
              stretch="auto"
              label="Cancel"
              onClick={() => {
                if (window.confirm("Discard the changes you are editing?")) {
                  setEditing(null);
                  setEditingId(null);
                }
              }}
            />
          </div>
        </div>
      )}

      {templates.length === 0 && !editing ? (
        <p className="py-6 text-body-sm-regular text-tertiary">
          No templates yet. Create one to give every new document a structure.
        </p>
      ) : (
        <div className="flex flex-col gap-2">
          {templates.map((template) => (
            <div
              key={template.id}
              className="flex flex-col gap-3 rounded-md border border-subtle p-3 sm:flex-row sm:items-center sm:justify-between"
            >
              <div className="flex min-w-0 flex-1 flex-col gap-1">
                <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
                  <span className="min-w-0 truncate text-body-sm-medium text-primary">{template.name}</span>
                  {template.is_default && (
                    <span className="shrink-0 rounded-full bg-accent-subtle px-2 py-0.5 text-caption-sm-regular text-accent-primary">
                      Default
                    </span>
                  )}
                  <span className="shrink-0 rounded-full bg-layer-1 px-2 py-0.5 text-caption-sm-regular text-tertiary">
                    {template.kind === "task" ? "Work item" : "Page"}
                  </span>
                </div>
                <span className="truncate text-caption-sm-regular text-tertiary">
                  {template.description ||
                    template.sections.map((section) => section.heading).join(" · ") ||
                    "No sections yet"}
                </span>
              </div>
              {isAdmin && (
                <div className="flex shrink-0 flex-wrap items-center gap-1">
                  {!template.is_default && (
                    <Button
                      variant="secondary"
                      size="md"
                      stretch="auto"
                      label="Set default"
                      onClick={() => void handleSetDefault(template)}
                    />
                  )}
                  <Button
                    variant="secondary"
                    size="md"
                    stretch="auto"
                    label="Duplicate"
                    onClick={() => void handleDuplicate(template)}
                  />
                  <Button
                    variant="secondary"
                    size="md"
                    stretch="auto"
                    label="Export"
                    onClick={() => exportTemplate(template)}
                  />
                  <Button
                    variant="secondary"
                    size="md"
                    stretch="auto"
                    label="Edit"
                    onClick={() => startEdit(template)}
                  />
                  <Button
                    variant="secondary"
                    size="md"
                    stretch="auto"
                    label="Delete"
                    onClick={() => void handleDelete(template)}
                  />
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
});
