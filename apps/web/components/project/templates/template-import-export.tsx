/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useRef, useState } from "react";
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
import { setToast } from "@plane/blocks/toast";
import type { TProjectTemplateFileSection } from "./template-format";
import { TemplateService } from "@plane/services";
import type { TProjectTemplate } from "@plane/types";
// local imports
import {
  parseTemplateFile,
  templateFileName,
  templateToFile,
  type TFormatBlock,
  type TImportError,
} from "./template-format";

const templateService = new TemplateService();

type Props = {
  workspaceSlug: string;
  projectId: string;
  onImported: () => void;
};

/**
 * Import a template from a pasted or uploaded JSON file, and export an existing
 * one. Import is all-or-nothing: every problem is listed with the line it came
 * from, and nothing is created until the file is clean.
 */
export const TemplateImportExport = observer(function TemplateImportExport(props: Props) {
  const { workspaceSlug, projectId, onImported } = props;
  const [isOpen, setIsOpen] = useState(false);
  const [raw, setRaw] = useState("");
  const [errors, setErrors] = useState<TImportError[]>([]);
  const [isImporting, setIsImporting] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);

  const reset = () => {
    setRaw("");
    setErrors([]);
  };

  const readFile = async (file: File) => {
    const text = await file.text();
    setRaw(text);
    setErrors([]);
  };

  const handleImport = async () => {
    const result = parseTemplateFile(raw);
    if (!result.ok) {
      setErrors(result.errors);
      return;
    }
    setErrors([]);
    setIsImporting(true);
    try {
      const { name, kind, description, rules, sections } = result.template;
      await templateService.create(workspaceSlug, projectId, {
        name,
        kind,
        is_default: false,
        description,
        rules,
        sections: sections.map((section, order) => ({
          key: section.key,
          heading: section.heading,
          placeholder: section.placeholder ?? "",
          prompt: section.prompt ?? "",
          blocks: section.blocks ?? [],
          source: section.source ?? "generated",
          collector: section.collector ?? "",
          coverage: section.coverage ?? [],
          order,
        })),
      });
      setToast({ type: "success", title: "Imported", message: `“${name}” was added.` });
      setIsOpen(false);
      reset();
      onImported();
    } catch (caught) {
      setErrors([
        {
          line: null,
          path: "",
          message:
            typeof caught === "object" && caught && "error" in caught
              ? String((caught as { error: unknown }).error)
              : "The server rejected the template.",
        },
      ]);
    } finally {
      setIsImporting(false);
    }
  };

  return (
    <>
      <Button
        variant="secondary"
        size="md"
        stretch="auto"
        label="Import JSON"
        onClick={() => {
          reset();
          setIsOpen(true);
        }}
      />
      <Dialog
        open={isOpen}
        onOpenChange={(open) => {
          setIsOpen(open);
          if (!open) reset();
        }}
      >
        <DialogContent size="lg">
          <DialogMain>
            <DialogHeader>
              <DialogHeading>
                <DialogTitle>Import a template</DialogTitle>
              </DialogHeading>
            </DialogHeader>
            <div className="flex flex-col gap-3 px-4 pb-4">
              <p className="text-body-sm-regular text-tertiary">
                Paste a template JSON file, or choose one. Nothing is created until the file is valid.
              </p>

              <div className="flex flex-wrap items-center gap-2">
                <input
                  ref={fileInput}
                  type="file"
                  accept="application/json,.json"
                  className="hidden"
                  onChange={(e) => {
                    const file = e.target.files?.[0];
                    if (file) void readFile(file);
                  }}
                />
                <Button
                  variant="secondary"
                  size="sm"
                  stretch="auto"
                  label="Choose file"
                  onClick={() => fileInput.current?.click()}
                />
                {raw && <span className="text-caption-sm-regular text-tertiary">{raw.split("\n").length} lines</span>}
              </div>

              <textarea
                className="font-mono min-h-40 w-full rounded-sm border border-subtle bg-layer-2 p-2 text-caption-sm-regular text-primary outline-none focus:border-accent-strong"
                spellCheck={false}
                placeholder='{"name": "Module design document", "sections": [...]}'
                value={raw}
                onChange={(e) => {
                  setRaw(e.target.value);
                  setErrors([]);
                }}
              />

              {errors.length > 0 && (
                <ul className="flex flex-col gap-1 rounded-sm border border-danger-subtle bg-danger-subtle/30 p-2">
                  {errors.map((error) => (
                    <li
                      key={`${error.line ?? 0}-${error.path}-${error.message.slice(0, 24)}`}
                      className="text-caption-sm-regular text-danger-primary"
                    >
                      {error.line !== null && <span className="font-medium">Line {error.line}: </span>}
                      {error.path && <span className="text-tertiary">{error.path} — </span>}
                      {error.message}
                    </li>
                  ))}
                </ul>
              )}

              <div className="flex flex-wrap items-center gap-2">
                <Button
                  variant="primary"
                  size="md"
                  stretch="auto"
                  label="Import"
                  disabled={!raw.trim()}
                  loading={isImporting}
                  onClick={() => void handleImport()}
                />
                <Button variant="secondary" size="md" stretch="auto" label="Cancel" onClick={() => setIsOpen(false)} />
              </div>
            </div>
          </DialogMain>
        </DialogContent>
      </Dialog>
    </>
  );
});

/** Download a template as a JSON file (same shape the importer accepts). */
export const exportTemplate = (template: TProjectTemplate) => {
  const json = templateToFile({
    name: template.name,
    kind: template.kind,
    description: template.description,
    rules: template.rules,
    sections: template.sections.map((section) => ({
      ...section,
      blocks: (section.blocks ?? []) as TFormatBlock[],
      rules: (section.rules ?? []) as NonNullable<TProjectTemplateFileSection["rules"]>,
    })),
  });
  const blob = new Blob([json], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = templateFileName(template.name);
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
};
