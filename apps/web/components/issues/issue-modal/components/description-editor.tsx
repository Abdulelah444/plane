/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import React, { useEffect, useRef, useState } from "react";
import { observer } from "mobx-react";
import type { Control } from "react-hook-form";
import { Controller } from "react-hook-form";
// plane imports
import { ETabIndices } from "@plane/constants";
import type { EditorRefApi } from "@plane/editor";
import { useTranslation } from "@plane/i18n";
import { setToast } from "@plane/blocks/toast";
import type { TIssue } from "@plane/types";
import { EFileAssetType } from "@plane/types";
import { Loader } from "@plane/blocks/skeleton";
import { getDescriptionPlaceholderI18n, getTabIndex } from "@plane/utils";
// components
import { useWritingSelectionActions } from "@/components/copilot/writing-selection-actions";
import { InlineEditDialog } from "@/components/copilot/inline-edit-dialog";
import { TemplatePickerDialog } from "@/components/copilot/template-picker-dialog";
import { TemplateService } from "@plane/services";
import { RichTextEditor } from "@/components/editor/rich-text";
// helpers
// hooks
import { useInlineEdit } from "@/hooks/use-inline-edit";
import { useSelectionAI } from "@/hooks/use-selection-ai";
import { useEditorAsset } from "@/hooks/store/use-editor-asset";
import { useWorkspace } from "@/hooks/store/use-workspace";
import useKeypress from "@/hooks/use-keypress";
import { usePlatformOS } from "@/hooks/use-platform-os";
// plane web services
import { WorkspaceService } from "@/services/workspace.service";
// services
import { AIService } from "@/services/ai.service";
const workspaceService = new WorkspaceService();
const aiService = new AIService();

type TIssueDescriptionEditorProps = {
  control: Control<TIssue>;
  isDraft: boolean;
  issueName: string;
  issueId: string | undefined;
  descriptionHtmlData: string | undefined;
  editorRef: React.MutableRefObject<EditorRefApi | null>;
  submitBtnRef: React.MutableRefObject<HTMLButtonElement | null>;
  workspaceSlug: string;
  projectId: string | null;
  handleFormChange: () => void;
  handleDescriptionHTMLDataChange: (descriptionHtmlData: string) => void;
  onAssetUpload: (assetId: string) => void;
  onClose: () => void;
};

export const IssueDescriptionEditor = observer(function IssueDescriptionEditor(props: TIssueDescriptionEditorProps) {
  const {
    control,
    isDraft,
    issueName,
    issueId,
    descriptionHtmlData,
    editorRef,
    submitBtnRef,
    workspaceSlug,
    projectId,
    handleFormChange,
    handleDescriptionHTMLDataChange,
    onAssetUpload,
    onClose,
  } = props;
  // i18n
  const { t } = useTranslation();
  // states
  const [templatePickerOpen, setTemplatePickerOpen] = useState(false);
  const templatePickerResolver = useRef<((html: string | null) => void) | null>(null);
  // store hooks
  const { getWorkspaceBySlug } = useWorkspace();
  const workspaceId = getWorkspaceBySlug(workspaceSlug?.toString())?.id ?? "";
  const { uploadEditorAsset, duplicateEditorAsset } = useEditorAsset();
  // platform
  const { isMobile } = usePlatformOS();
  // inline AI edits (``/ai`` slash command + selection menu): one review dialog,
  // told where its draft goes so Accept / Run in background say what will change.
  const { onInlineEdit, dialogProps } = useInlineEdit(workspaceSlug?.toString() ?? "");
  // The AI dropdown on a selection: inferred actions for this text, in this form.
  const selectionAI = useSelectionAI({
    workspaceSlug: workspaceSlug?.toString() ?? "",
    document: { type: "work item", title: issueName ?? "New work item", surface: "the work item description" },
    onInlineEdit: (params) =>
      onInlineEdit({ ...params, allowBackground: true, targetLabel: "the work item description" }),
  });
  // The description's selection bar and right-click menu both offer "Ask copilot" over the text.
  const writingSelectionActions = useWritingSelectionActions();

  const { getIndex } = getTabIndex(ETabIndices.ISSUE_FORM, isMobile);

  useEffect(() => {
    if (descriptionHtmlData) handleDescriptionHTMLDataChange(descriptionHtmlData);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [descriptionHtmlData]);

  const handleKeyDown = (event: KeyboardEvent) => {
    if (editorRef.current?.isEditorReadyToDiscard()) {
      onClose();
    } else {
      setToast({
        type: "error",
        title: "Error!",
        message: "Editor is still processing changes. Please wait before proceeding.",
      });
      event.preventDefault(); // Prevent default action if editor is not ready to discard
    }
  };

  useKeypress("Escape", handleKeyDown);

  // handlers
  const handleSaveAsTemplate = async () => {
    if (!workspaceSlug || !projectId) return;

    const headings = editorRef.current?.getHeadings() ?? [];
    const sections = headings
      .filter((heading) => heading.level >= 1 && heading.level <= 3)
      .map((heading) => heading.text.trim())
      .filter(Boolean);
    if (sections.length === 0) {
      setToast({
        type: "error",
        title: "No headings",
        message: "Add some headings (# or ##) to the description first, then save it as a template.",
      });
      return;
    }

    const name = window.prompt("Template name", issueName?.trim() || "My template");
    if (!name || !name.trim()) return;

    const templateService = new TemplateService();
    try {
      await templateService.create(workspaceSlug.toString(), projectId, {
        name: name.trim(),
        kind: "task",
        is_default: false,
        sections: sections.map((heading) => ({ heading, prompt: "" })),
      });
      setToast({ type: "success", title: "Saved", message: `Template "${name.trim()}" created` });
    } catch (caught) {
      const message =
        typeof caught === "object" && caught && "error" in caught
          ? String((caught as { error: unknown }).error)
          : "Could not save the template.";
      setToast({ type: "error", title: "Error", message });
    }
  };

  const handleRegenerateSection = async (params: { heading: string; prompt: string; currentBody: string }) => {
    if (!workspaceSlug || !projectId) return null;
    try {
      const result = await aiService.regenerateSection(workspaceSlug.toString(), projectId, {
        heading: params.heading,
        prompt: params.prompt,
        current_body: params.currentBody,
      });
      return result.html;
    } catch (caught) {
      const message =
        typeof caught === "object" && caught && "error" in caught
          ? String((caught as { error: unknown }).error)
          : "Section regeneration failed.";
      setToast({ type: "error", title: "Could not regenerate", message });
      return null;
    }
  };

  // ``/template`` removes the query and inserts the picked template's section HTML,
  // so we surface a picker and resolve the promise on pick/close.
  const handlePickTemplate = () =>
    new Promise<string | null>((resolve) => {
      templatePickerResolver.current = resolve;
      setTemplatePickerOpen(true);
    });

  const handleTemplatePicked = (html: string) => templatePickerResolver.current?.(html);

  const handleTemplateClose = () => {
    templatePickerResolver.current?.(null);
    templatePickerResolver.current = null;
    setTemplatePickerOpen(false);
  };

  return (
    <div className="relative rounded-lg border border-subtle-1 bg-layer-2 transition-[background-color,border-color,box-shadow] focus-within:border-accent-strong focus-within:bg-layer-2 focus-within:ring-2 focus-within:ring-accent-strong/20 hover:border-strong hover:bg-layer-2-hover focus-within:hover:border-accent-strong focus-within:hover:bg-layer-2">
      {descriptionHtmlData === undefined || !projectId ? (
        <Loader className="max-h-64 min-h-[120px] space-y-2 overflow-hidden rounded-md border border-subtle p-3 py-2 pt-3">
          <Loader.Item width="100%" height="26px" />
          <div className="flex items-center gap-2">
            <Loader.Item width="26px" height="26px" />
            <Loader.Item width="400px" height="26px" />
          </div>
          <div className="flex items-center gap-2">
            <Loader.Item width="26px" height="26px" />
            <Loader.Item width="400px" height="26px" />
          </div>
          <Loader.Item width="80%" height="26px" />
          <div className="flex items-center gap-2">
            <Loader.Item width="50%" height="26px" />
          </div>
          <div className="border-0.5 absolute right-3.5 bottom-2 z-10 flex items-center gap-2">
            <Loader.Item width="100px" height="26px" />
            <Loader.Item width="50px" height="26px" />
          </div>
        </Loader>
      ) : (
        <>
          <Controller
            name="description_html"
            control={control}
            render={({ field: { value, onChange } }) => (
              <RichTextEditor
                editable
                id="issue-modal-editor"
                initialValue={value ?? ""}
                value={descriptionHtmlData}
                workspaceSlug={workspaceSlug?.toString()}
                workspaceId={workspaceId}
                projectId={projectId}
                aiHandler={{
                  onRegenerateSection: handleRegenerateSection,
                  onPickTemplate: handlePickTemplate,
                  onInlineEdit: (params) =>
                    onInlineEdit({ ...params, allowBackground: true, targetLabel: "the work item description" }),
                  selectionAI,
                }}
                onChange={(_description: object, description_html: string) => {
                  onChange(description_html);
                  handleFormChange();
                }}
                onEnterKeyPress={() => submitBtnRef?.current?.click()}
                ref={editorRef}
                tabIndex={getIndex("description_html")}
                placeholder={(isFocused, description) => t(getDescriptionPlaceholderI18n(isFocused, description))}
                searchMentionCallback={async (payload) =>
                  await workspaceService.searchEntity(workspaceSlug?.toString() ?? "", {
                    ...payload,
                    project_id: projectId?.toString() ?? "",
                  })
                }
                containerClassName="pt-3 min-h-[120px]"
                selectionActions={writingSelectionActions}
                uploadFile={async (blockId, file) => {
                  try {
                    const { asset_id } = await uploadEditorAsset({
                      blockId,
                      data: {
                        entity_identifier: issueId ?? "",
                        entity_type: isDraft
                          ? EFileAssetType.DRAFT_ISSUE_DESCRIPTION
                          : EFileAssetType.ISSUE_DESCRIPTION,
                      },
                      file,
                      projectId,
                      workspaceSlug,
                    });
                    onAssetUpload(asset_id);
                    return asset_id;
                  } catch (error) {
                    console.log("Error in uploading issue asset:", error);
                    throw new Error("Asset upload failed. Please try again later.", { cause: error });
                  }
                }}
                duplicateFile={async (assetId: string) => {
                  try {
                    const { asset_id } = await duplicateEditorAsset({
                      assetId,
                      entityId: issueId,
                      entityType: isDraft ? EFileAssetType.DRAFT_ISSUE_DESCRIPTION : EFileAssetType.ISSUE_DESCRIPTION,
                      projectId,
                      workspaceSlug,
                    });
                    onAssetUpload(asset_id);
                    return asset_id;
                  } catch {
                    throw new Error("Asset duplication failed. Please try again later.");
                  }
                }}
              />
            )}
          />
          <div className="border-0.5 z-10 flex items-center justify-end gap-2 p-3">
            {projectId && (
              <button
                type="button"
                className="flex items-center gap-1 rounded-sm bg-surface-2 px-1.5 py-1 text-caption-sm-regular hover:bg-layer-1"
                onClick={handleSaveAsTemplate}
                tabIndex={-1}
                title="Save this description's headings as a project template"
              >
                Save as template
              </button>
            )}
          </div>
        </>
      )}
      {projectId && (
        <TemplatePickerDialog
          isOpen={templatePickerOpen}
          workspaceSlug={workspaceSlug?.toString() ?? ""}
          projectId={projectId}
          kind="task"
          onClose={handleTemplateClose}
          onPick={handleTemplatePicked}
        />
      )}
      <InlineEditDialog {...dialogProps} />
    </div>
  );
});
