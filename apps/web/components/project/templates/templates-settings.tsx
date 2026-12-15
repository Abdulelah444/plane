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

const templateService = new TemplateService();

let sectionSeq = 0;
const newSection = (order: number): TProjectTemplateSection => ({
  id: `new-${++sectionSeq}`,
  heading: "",
  prompt: "",
  order,
});

const emptyTemplate = (): TProjectTemplateInput => ({
  name: "",
  kind: "task",
  is_default: false,
  sections: [newSection(0)],
});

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

  const updateSection = (index: number, patch: Partial<TProjectTemplateSection>) => {
    setEditing((prev) =>
      prev
        ? {
            ...prev,
            sections: prev.sections.map((section, i) => (i === index ? { ...section, ...patch } : section)),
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
    const clean = editing.sections.filter((section) => section.heading.trim());
    if (clean.length === 0) {
      setError("Add at least one section with a heading.");
      return;
    }
    setIsSaving(true);
    try {
      const payload: TProjectTemplateInput = {
        name: editing.name.trim(),
        kind: editing.kind,
        is_default: editing.is_default,
        sections: clean.map((section, i) => ({ heading: section.heading.trim(), prompt: section.prompt, order: i })),
      };
      if (editingId) await templateService.update(workspaceSlug, projectId, editingId, payload);
      else await templateService.create(workspaceSlug, projectId, payload);
      setEditing(null);
      setEditingId(null);
      void mutate();
      setToast({ type: "success", title: "Saved", message: "Template saved." });
    } catch (caught) {
      setError(
        typeof caught === "object" && caught && "error" in caught
          ? String((caught as { error: unknown }).error)
          : "Could not save the template."
      );
    } finally {
      setIsSaving(false);
    }
  };

  const handleDelete = async (template: TProjectTemplate) => {
    if (!window.confirm(`Delete “${template.name}”?`)) return;
    await templateService.delete(workspaceSlug, projectId, template.id);
    void mutate();
  };

  const handleDuplicate = async (template: TProjectTemplate) => {
    await templateService.duplicate(workspaceSlug, projectId, template.id);
    void mutate();
  };

  const handleSetDefault = async (template: TProjectTemplate) => {
    await templateService.update(workspaceSlug, projectId, template.id, { is_default: true });
    void mutate();
  };

  if (isLoading) return <div className="py-6 text-body-sm-regular text-tertiary">Loading templates…</div>;

  return (
    <div className="flex flex-col gap-6">
      <div className="flex items-center justify-between gap-4">
        <div className="flex flex-col">
          <h3 className="text-h6-medium text-primary">Templates</h3>
          <p className="text-body-sm-regular text-tertiary">
            Reusable document structures for work items and pages. Pick one when creating, or fill the sections with AI
            from a document.
          </p>
        </div>
        {isAdmin && !editing && (
          <Button
            variant="primary"
            size="md"
            stretch="auto"
            label="New template"
            onClick={() => {
              setEditingId(null);
              setEditing(emptyTemplate());
            }}
          />
        )}
      </div>

      {editing && (
        <div className="flex flex-col gap-4 rounded-md border border-subtle p-4">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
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

          <div className="flex flex-col gap-2">
            <span className="text-caption-md-medium text-secondary">Sections</span>
            {editing.sections.map((section, index) => (
              <div
                key={section.id ?? `section-${section.order}`}
                className="flex flex-col gap-2 rounded-sm border border-subtle p-3"
              >
                <div className="flex items-center gap-2">
                  <InputField
                    label={`Heading ${index + 1}`}
                    placeholder="What it is"
                    value={section.heading}
                    onChange={(e) => updateSection(index, { heading: e.target.value })}
                    orientation="vertical"
                    size="md"
                  />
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
                    onClick={() => setEditing({ ...editing, sections: editing.sections.filter((_, i) => i !== index) })}
                  />
                </div>
                <textarea
                  className="min-h-16 w-full rounded-sm border border-subtle bg-layer-2 p-2 text-body-sm-regular text-primary outline-none focus:border-accent-strong"
                  placeholder="Instructions the AI follows to write this section…"
                  value={section.prompt}
                  onChange={(e) => updateSection(index, { prompt: e.target.value })}
                />
              </div>
            ))}
            <div className="flex items-center gap-2">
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

          <div className="flex items-center gap-2">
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
                setEditing(null);
                setEditingId(null);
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
              className="flex items-center justify-between gap-3 rounded-md border border-subtle p-3"
            >
              <div className="flex min-w-0 flex-col gap-1">
                <div className="flex items-center gap-2">
                  <span className="truncate text-body-sm-medium text-primary">{template.name}</span>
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
                  {template.sections.map((section) => section.heading).join(" · ")}
                </span>
              </div>
              {isAdmin && (
                <div className="flex shrink-0 items-center gap-1">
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
                    label="Edit"
                    onClick={() => {
                      setEditingId(template.id);
                      setEditing({
                        name: template.name,
                        kind: template.kind,
                        is_default: template.is_default,
                        sections: template.sections,
                      });
                    }}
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
