/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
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
// components
import { useSectionGeneration } from "@/hooks/use-section-generation";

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
  const { isOpen, onClose, workspaceSlug, projectId, layout, getEditorRef, initialSource = "" } = props;
  const [source, setSource] = useState(initialSource);
  const { isGenerating, hasTemplate, generateAndInsert, insertEmptySections } = useSectionGeneration({
    workspaceSlug,
    projectId,
    layout,
  });

  const handleInsertTemplate = () => {
    insertEmptySections(getEditorRef);
    onClose();
  };

  const handleSubmit = async () => {
    await generateAndInsert(getEditorRef, source);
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
              <DialogTitle>Sections</DialogTitle>
            </DialogHeading>
          </DialogHeader>

          <div className="flex flex-col gap-3 px-4 pb-4">
            {!hasTemplate ? (
              <p className="rounded-sm bg-warning-subtle px-3 py-2 text-body-sm-regular text-warning-primary">
                This project has no section template yet. Add one in Project settings → AI.
              </p>
            ) : (
              <>
                <div className="flex flex-col gap-2 rounded-md border border-subtle p-3">
                  <span className="text-body-sm-medium text-primary">Insert the section template</span>
                  <span className="text-body-sm-regular text-tertiary">
                    Adds each section as a named, fillable block — the structure of this document — so you can write
                    each part yourself.
                  </span>
                  <Button
                    variant="primary"
                    size="md"
                    stretch="auto"
                    label="Insert template"
                    onClick={handleInsertTemplate}
                  />
                </div>

                <div className="flex items-center gap-3 py-1">
                  <div className="bg-subtle h-px grow" />
                  <span className="text-caption-sm-regular text-tertiary">or generate from a document</span>
                  <div className="bg-subtle h-px grow" />
                </div>

                <p className="text-body-sm-regular text-tertiary">
                  Give the copilot a document. It writes each section from it, using that section&apos;s own prompt.
                </p>

                <textarea
                  className="font-mono min-h-40 w-full rounded-sm border border-subtle bg-layer-2 p-2 text-body-sm-regular text-primary outline-none focus:border-accent-strong"
                  placeholder="Paste a spec, design note or any source document…"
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
                      onChange={async (e) => {
                        const file = e.target.files?.[0];
                        // Text, Markdown and HTML only: there is no PDF/docx parser.
                        if (file) setSource(await file.text());
                      }}
                    />
                  </label>
                  <div className="grow" />
                  <Button variant="secondary" size="md" stretch="auto" label="Cancel" onClick={onClose} />
                  <Button
                    variant="primary"
                    size="md"
                    stretch="auto"
                    label={isGenerating ? "Generating…" : "Generate"}
                    onClick={() => void handleSubmit()}
                    loading={isGenerating}
                    disabled={!source.trim()}
                  />
                </div>
              </>
            )}
          </div>
        </DialogMain>
      </DialogContent>
    </Dialog>
  );
});
