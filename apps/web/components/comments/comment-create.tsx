/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { observer } from "mobx-react";
import { useForm, Controller } from "react-hook-form";
// plane imports
import { CommentBox } from "@plane/blocks/comment-box";
import { EIssueCommentAccessSpecifier } from "@plane/constants";
import type { EditorRefApi, TEditorSelectionActions } from "@plane/editor";
import { useTranslation } from "@plane/i18n";
import type { TIssueComment, TCommentsOperations, TCommentAnchorTarget } from "@plane/types";
import { isCommentEmpty } from "@plane/utils";
import { CloseOutline } from "@makeplane/propel/icons";
// components
import { useWritingSelectionActions } from "@/components/copilot/writing-selection-actions";
import { InlineEditDialog } from "@/components/copilot/inline-edit-dialog";
import { LiteTextEditor } from "@/components/editor/lite-text";
import { IssueCommentToolbar } from "@/components/editor/lite-text/toolbar";
import { QuoteChip } from "@/components/comments/quote-chip";
// hooks
import { useSelectionAI, useSelectionAIMenuItem } from "@/hooks/use-selection-ai";
import { useSurfaceInlineEdit } from "@/hooks/use-surface-inline-edit";
import { useWorkspace } from "@/hooks/store/use-workspace";
// services
import { FileService } from "@/services/file.service";

type TCommentCreate = {
  entityId: string;
  workspaceSlug: string;
  /**
   * Work item comment operations. Not needed when the composer is handed its
   * own submit path (`onSubmitQuote`) and uploads, as a page's composer is.
   */
  activityOperations?: TCommentsOperations;
  projectId?: string;
  onSubmitCallback?: (elementId: string) => void;
  /**
   * When set, the composer shows a quote chip per entry on top and submits a
   * single anchored comment for all of them through `onSubmitQuote` instead of
   * the plain create path.
   */
  quotes?: TCommentQuote[];
  /** Submit the comment attached to `quotes`; returns the new comment id on success. */
  onSubmitQuote?: (
    data: Partial<Omit<TIssueComment, "anchors">>,
    quotes: TCommentQuote[]
  ) => Promise<string | undefined>;
  /** Submit a plain comment (no quote), e.g. a new general discussion thread. */
  onSubmit?: (data: Partial<Omit<TIssueComment, "anchors">>) => Promise<string | undefined>;
  /** Pre-filled body when editing an existing comment (defaults to an empty paragraph). */
  initialHtml?: string;
  /** Label of the submit button (defaults to "Comment"). */
  submitLabel?: string;
  /** Esc (or an empty post) dismisses the composer; used by a draft margin card. */
  onCancel?: () => void;
  /** Focus the editor on mount (a draft card opens ready to type). */
  autoFocus?: boolean;
  /** Dismiss one quote chip (by its thread id) without submitting. */
  onClearQuote?: (threadId: string) => void;
  /**
   * What else the composer's text-selection bar offers. "Ask copilot" is
   * always there; a host whose comments are anchored on a document spreads the
   * thread's own actions in too, so a selection can also be quoted into a new
   * comment.
   */
  selectionActions?: TEditorSelectionActions;
};

/** The quote chip shown above the composer. */
export type TCommentQuote = {
  threadId: string;
  text: string;
  /** The stable card/row/field id the quote points at, when on a data block. */
  target?: TCommentAnchorTarget;
};

// services
const fileService = new FileService();

export const CommentCreate = observer(function CommentCreate(props: TCommentCreate) {
  const {
    workspaceSlug,
    entityId,
    activityOperations,
    projectId,
    onSubmitCallback,
    quotes,
    onSubmitQuote,
    onSubmit: onSubmitComment,
    initialHtml,
    submitLabel,
    onCancel,
    autoFocus,
    onClearQuote,
    selectionActions,
  } = props;
  // translation
  const { t } = useTranslation();
  // states
  const [uploadedAssetIds, setUploadedAssetIds] = useState<string[]>([]);
  const [isEditorReady, setIsEditorReady] = useState(false);
  // refs
  const editorRef = useRef<EditorRefApi>(null);
  // Take focus once the editor is ready when the host asks for it (a dedup
  // "Comment" opens the thread with its reply box focused). The editor may
  // mount before the request arrives, so focus when either changes, not only
  // on mount.
  useEffect(() => {
    if (autoFocus && isEditorReady) editorRef.current?.focus(undefined);
  }, [autoFocus, isEditorReady]);
  // store hooks
  const workspaceStore = useWorkspace();
  // The comment body's right-click menu offers "Ask copilot" about the text it opened on.
  const writingSelectionActions = useWritingSelectionActions();
  // The comment body's own inline AI edits: the same review dialog as every other
  // writing surface, from the selection bar and the right-click menu, with "Run in
  // background" for a long draft. A comment holds plain text, so an accepted draft
  // is inserted at the caret.
  const {
    aiHandler: commentInlineAiHandler,
    selectionActions: commentAiSelectionActions,
    dialogProps: commentInlineDialogProps,
  } = useSurfaceInlineEdit({
    workspaceSlug,
    targetLabel: "this comment",
    getDocument: () => editorRef.current?.getDocumentText() ?? null,
  });
  // The comment body's AI dropdown: what to do with the text someone selected while
  // writing it. No item state here — a draft comment is about nothing yet.
  const inlineEditForComment = useCallback(
    (params: Parameters<NonNullable<typeof commentInlineAiHandler.onInlineEdit>>[0]) =>
      commentInlineAiHandler.onInlineEdit?.(params) ?? Promise.resolve(null),
    [commentInlineAiHandler]
  );
  const commentSelectionAI = useSelectionAI({
    workspaceSlug,
    document: { type: "comment", title: "A new comment", surface: "this comment" },
    onInlineEdit: inlineEditForComment,
  });
  // The review dialog when the surface has one, and the dropdown either way.
  const commentAiHandler = { ...commentInlineAiHandler, selectionAI: commentSelectionAI };
  const { selectionActions: commentAiMenuActions } = useSelectionAIMenuItem(commentSelectionAI);
  // derived values
  const workspaceId = workspaceStore.getWorkspaceBySlug(workspaceSlug)?.id as string;
  // form info
  const {
    handleSubmit,
    control,
    watch,
    formState: { isSubmitting },
    reset,
  } = useForm<Partial<Omit<TIssueComment, "anchors">>>({
    defaultValues: {
      comment_html: initialHtml ?? "<p></p>",
    },
  });

  const onSubmit = async (formData: Partial<Omit<TIssueComment, "anchors">>) => {
    try {
      let comment: Partial<TIssueComment> | undefined;
      if (quotes && quotes.length > 0 && onSubmitQuote) {
        const id = await onSubmitQuote(formData, quotes);
        comment = id ? ({ id } as Partial<TIssueComment>) : undefined;
      } else if (onSubmitComment) {
        const id = await onSubmitComment(formData);
        comment = id ? ({ id } as Partial<TIssueComment>) : undefined;
      } else if (activityOperations) {
        comment = await activityOperations.createComment(formData);
      }
      if (comment?.id) onSubmitCallback?.(comment.id);
      if (uploadedAssetIds.length > 0) {
        if (projectId) {
          await fileService.updateBulkProjectAssetsUploadStatus(workspaceSlug, projectId.toString(), entityId, {
            asset_ids: uploadedAssetIds,
          });
        } else {
          await fileService.updateBulkWorkspaceAssetsUploadStatus(workspaceSlug, entityId, {
            asset_ids: uploadedAssetIds,
          });
        }
        setUploadedAssetIds([]);
      }
    } catch (error) {
      console.error(error);
    } finally {
      reset({
        comment_html: "<p></p>",
      });
      editorRef.current?.clearEditor();
    }
  };

  const commentHTML = watch("comment_html");
  const isEmpty = isCommentEmpty(commentHTML ?? undefined);
  const canSubmit = !isEmpty && isEditorReady && !!editorRef.current?.isEditorReadyToDiscard();

  return (
    // oxlint-disable-next-line jsx_a11y/no-static-element-interactions -- the wrapper catches Enter to submit the comment
    <div
      className="sticky bottom-0 z-[4] bg-surface-1 sm:static"
      onKeyDown={(e) => {
        if (e.key === "Escape" && onCancel) {
          e.preventDefault();
          e.stopPropagation();
          onCancel();
          return;
        }
        if (e.key !== "Enter" || e.shiftKey || e.ctrlKey || e.metaKey) return;
        if (isEmpty) {
          // An empty post dismisses the draft instead of sending nothing. This is read
          // here rather than in the editor's Enter callback: that callback is captured
          // when the editor is created and would keep the initial, empty value.
          if (onCancel) {
            e.preventDefault();
            onCancel();
          }
          return;
        }
        if (!isSubmitting && editorRef.current?.isEditorReadyToDiscard()) handleSubmit(onSubmit)(e);
      }}
    >
      {quotes && quotes.length > 0 && (
        <div className="flex flex-col gap-1 px-1 pb-1" data-testid="comment-quote-chip-container">
          {quotes.map((quote) => (
            <QuoteChip
              key={quote.threadId}
              text={quote.text}
              target={quote.target}
              trailing={
                onClearQuote ? (
                  <button
                    type="button"
                    aria-label={t("issue.comments.thread.quote.remove")}
                    data-testid="quote-remove"
                    className="grid size-5 place-items-center rounded-sm text-tertiary hover:bg-surface-2 hover:text-primary"
                    onClick={(e) => {
                      e.preventDefault();
                      onClearQuote(quote.threadId);
                    }}
                  >
                    <CloseOutline className="size-3.5" />
                  </button>
                ) : undefined
              }
            />
          ))}
        </div>
      )}
      <Controller
        name="access"
        control={control}
        render={({ field: { onChange: onAccessChange, value: accessValue } }) => (
          <Controller
            name="comment_html"
            control={control}
            render={({ field: { value, onChange } }) => (
              <CommentBox
                submitLabel={submitLabel ?? t("common.comment")}
                onSubmit={() => void handleSubmit(onSubmit)()}
                canSubmit={canSubmit}
                isSubmitting={isSubmitting}
                toolbar={
                  <IssueCommentToolbar
                    accessSpecifier={accessValue ?? EIssueCommentAccessSpecifier.INTERNAL}
                    handleAccessChange={onAccessChange}
                    executeCommand={(item) => {
                      // TODO: update this while toolbar homogenization
                      // @ts-expect-error type mismatch here
                      editorRef.current?.executeMenuItemCommand({
                        itemKey: item.itemKey,
                        ...item.extraProps,
                      });
                    }}
                    handleSubmit={(e) => void handleSubmit(onSubmit)(e)}
                    isCommentEmpty={isEmpty}
                    isSubmitting={isSubmitting}
                    showAccessSpecifier={false}
                    showSubmitButton={false}
                    editorRef={isEditorReady ? editorRef.current : null}
                  />
                }
                editor={
                  <LiteTextEditor
                    editable
                    workspaceId={workspaceId}
                    id={"add_comment_" + entityId}
                    value={initialHtml ?? "<p></p>"}
                    workspaceSlug={workspaceSlug}
                    projectId={projectId}
                    autofocus={autoFocus}
                    onEnterKeyPress={(e) => {
                      if (!isEmpty && !isSubmitting) {
                        handleSubmit(onSubmit)(e);
                      }
                    }}
                    ref={editorRef}
                    handleEditorReady={setIsEditorReady}
                    initialValue={value ?? initialHtml ?? "<p></p>"}
                    containerClassName="min-h-min max-h-[200px] overflow-y-auto overscroll-y-contain"
                    onChange={(comment_json, comment_html) => onChange(comment_html)}
                    isSubmitting={isSubmitting}
                    uploadFile={async (blockId, file) => {
                      if (!activityOperations) return "";
                      const { asset_id } = await activityOperations.uploadCommentAsset(blockId, file);
                      setUploadedAssetIds((prev) => [...prev, asset_id]);
                      return asset_id;
                    }}
                    duplicateFile={async (assetId: string) => {
                      if (!activityOperations) return "";
                      const { asset_id } = await activityOperations.duplicateCommentAsset(assetId);
                      setUploadedAssetIds((prev) => [...prev, asset_id]);
                      return asset_id;
                    }}
                    variant="none"
                    parentClassName="w-full rounded-none border-0 p-0"
                    aiHandler={commentAiHandler}
                    selectionActions={{
                      ...writingSelectionActions,
                      ...selectionActions,
                      ...commentAiSelectionActions,
                      ...commentAiMenuActions,
                    }}
                    displayConfig={{
                      fontSize: "small-font",
                    }}
                  />
                }
              />
            )}
          />
        )}
      />
      <InlineEditDialog {...commentInlineDialogProps} />
    </div>
  );
});
