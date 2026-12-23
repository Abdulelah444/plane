/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { ReactNode } from "react";
import { useCallback, useEffect, useState } from "react";
import { observer } from "mobx-react";
import { usePathname } from "next/navigation";
// plane imports
import { Avatar } from "@makeplane/propel/components/avatar";
import { ActivityCommentCard, ActivityCommentHeader, ActivityTimelineTimestamp } from "@plane/blocks/activity";
import type { EditorRefApi } from "@plane/editor";
import { useHashScroll } from "@plane/hooks";
import { useTranslation } from "@plane/i18n";
import { GlobeOutline, LockOutline } from "@makeplane/propel/icons";
import { EIssueCommentAccessSpecifier } from "@plane/types";
import type { TCommentsOperations, TIssueComment } from "@plane/types";
import { calculateTimeAgo, getFileURL, renderFormattedDate, renderFormattedTime } from "@plane/utils";
// components
import { useAskCopilotSelectionAction } from "@/components/copilot/ask-copilot-selection";
import { useWritingSelectionActions } from "@/components/copilot/writing-selection-actions";
import { LiteTextEditor } from "@/components/editor/lite-text";
// local imports
import { CommentReactions } from "../comment-reaction";
import { CommentCardEditForm } from "./edit-form";
import { QuoteChip } from "../quote-chip";
import { EmojiReactionButton, EmojiReactionPicker } from "@plane/blocks/emoji-reaction";
import { useMember } from "@/hooks/store/use-member";
import { useSurfaceInlineEdit } from "@/hooks/use-surface-inline-edit";
import { useOptionalCommentThreads } from "@/components/issues/issue-detail/comment-threads/provider";
import { useOptionalPageCommentThreads } from "@/components/pages/editor/comment-threads/provider";

export type TCommentCardDisplayProps = {
  activityOperations: TCommentsOperations;
  comment: TIssueComment;
  disabled: boolean;
  entityId: string;
  projectId?: string;
  readOnlyEditorRef: React.RefObject<EditorRefApi | null>;
  showAccessSpecifier: boolean;
  workspaceId: string;
  workspaceSlug: string;
  isEditing?: boolean;
  setIsEditing?: (isEditing: boolean) => void;
  renderFooter?: (ReactionsComponent: ReactNode | null) => ReactNode;
  renderQuickActions?: () => ReactNode;
  /** Draw the timeline rail down to the next entry. */
  showConnector?: boolean;
};

export const CommentCardDisplay = observer(function CommentCardDisplay(props: TCommentCardDisplayProps) {
  const {
    activityOperations,
    comment,
    disabled,
    projectId,
    readOnlyEditorRef,
    showAccessSpecifier,
    workspaceId,
    workspaceSlug,
    isEditing = false,
    setIsEditing,
    renderFooter,
    renderQuickActions,
    showConnector = true,
  } = props;
  // states
  const [isHighlighted, setIsHighlighted] = useState(false);
  // state
  const [isPickerOpen, setIsPickerOpen] = useState(false);
  // store hooks
  const { getUserDetails } = useMember();
  const { t } = useTranslation();
  // A comment lives in exactly one surface: a work item, or a page. Both expose
  // the same thread actions, so the card reads whichever is mounted.
  const workItemThreads = useOptionalCommentThreads();
  const pageThreads = useOptionalPageCommentThreads();
  const commentThreads = workItemThreads ?? pageThreads;
  // A read-only comment's menu offers "Ask copilot" about the text it opened on.
  const writingSelectionActions = useWritingSelectionActions();
  // The selection bar's "Ask copilot" button sits beside the thread's Comment button.
  const askCopilotSelectionAction = useAskCopilotSelectionAction();
  // A comment's own inline AI edits: nothing to edit in a read-only comment, so
  // only the right-click menu's "Ask copilot" row travels from it below.
  const { selectionActions: commentAiSelectionActions } = useSurfaceInlineEdit({
    workspaceSlug,
    targetLabel: "this comment",
    getDocument: () => readOnlyEditorRef.current?.getDocumentText() ?? null,
  });
  // derived values
  const userDetails = getUserDetails(comment?.actor);
  const displayName = comment?.actor_detail?.is_bot
    ? comment?.actor_detail?.first_name + `Bot`
    : (userDetails?.display_name ?? comment?.actor_detail?.display_name);
  const avatarUrl = userDetails?.avatar_url ?? comment?.actor_detail?.avatar_url;

  const userReactions = activityOperations.userReactions(comment.id);

  // navigation
  const pathname = usePathname();
  // derived values
  const commentBlockId = `comment-${comment?.id}`;
  // Check if there are any reactions to determine if we should render the footer
  const reactionIds = activityOperations.reactionIds(comment.id);
  const hasReactions = reactionIds && Object.keys(reactionIds).some((key) => reactionIds[key]?.length > 0);

  // scroll to comment
  const { isHashMatch } = useHashScroll({
    elementId: commentBlockId,
    pathname,
  });

  useEffect(() => {
    if (!isHashMatch) return;
    setIsHighlighted(true);
    const timeout = setTimeout(() => {
      setIsHighlighted(false);
    }, 8000);

    return () => clearTimeout(timeout);
  }, [isHashMatch]);

  const handleEmojiSelect = useCallback(
    (emoji: string) => {
      if (!userReactions) return;
      // emoji is already in decimal string format from EmojiReactionPicker
      void activityOperations.react(comment.id, emoji, userReactions);
    },
    [activityOperations, comment.id, userReactions]
  );

  const shouldRenderReactions = hasReactions && !disabled;

  const reactions = shouldRenderReactions ? (
    <CommentReactions comment={comment} disabled={disabled} activityOperations={activityOperations} />
  ) : null;

  return (
    <ActivityCommentCard
      id={comment.id}
      showConnector={showConnector}
      highlighted={isHighlighted}
      avatar={
        <Avatar alt={displayName} fallback={displayName?.[0]?.toUpperCase()} size="2xs" src={getFileURL(avatarUrl)} />
      }
      header={
        <ActivityCommentHeader
          author={displayName}
          action="commented"
          visibilityIcon={
            showAccessSpecifier ? (
              comment.access === EIssueCommentAccessSpecifier.INTERNAL ? (
                <LockOutline className="size-3" />
              ) : (
                <GlobeOutline className="size-3" />
              )
            ) : undefined
          }
          timestamp={
            <ActivityTimelineTimestamp
              tooltip={`${renderFormattedDate(comment.created_at)} at ${renderFormattedTime(comment.created_at)}`}
            >
              {calculateTimeAgo(comment.created_at)}
              {comment.edited_at && " (edited)"}
            </ActivityTimelineTimestamp>
          }
          actions={
            !disabled ? (
              <>
                <EmojiReactionPicker
                  isOpen={isPickerOpen}
                  handleToggle={setIsPickerOpen}
                  onChange={handleEmojiSelect}
                  disabled={disabled}
                  render={<EmojiReactionButton />}
                  placement="bottom-start"
                />
                {renderQuickActions ? renderQuickActions() : null}
              </>
            ) : undefined
          }
        />
      }
      footer={!isEditing && reactions ? (renderFooter ? renderFooter(reactions) : reactions) : undefined}
    >
      <div id={commentBlockId}>
        {comment.anchors?.length > 0 && !isEditing && (
          <div className="flex flex-col gap-1 pb-1.5" data-testid="comment-anchor-quote">
            {comment.anchors.map((anchor) => (
              <QuoteChip
                key={anchor.thread_id}
                text={anchor.quoted_text}
                target={anchor.target ?? undefined}
                onClick={commentThreads ? () => commentThreads.revealThread(anchor.thread_id) : undefined}
              />
            ))}
          </div>
        )}
        {isEditing && setIsEditing ? (
          <CommentCardEditForm
            activityOperations={activityOperations}
            comment={comment}
            isEditing={isEditing}
            readOnlyEditorRef={readOnlyEditorRef.current}
            setIsEditing={setIsEditing}
            projectId={projectId}
            workspaceId={workspaceId}
            workspaceSlug={workspaceSlug}
          />
        ) : (
          <LiteTextEditor
            editable={false}
            ref={readOnlyEditorRef}
            id={comment.id}
            initialValue={comment.comment_html ?? ""}
            // A selection in a comment can be quoted into a new comment, so a
            // thread can be raised about the comment's own text.
            selectionActions={
              commentThreads
                ? {
                    commentLabel: t("issue.comments.thread.actions.comment"),
                    onCommentSelection: ({ text, prefix, suffix }) =>
                      commentThreads.startCommentOnQuote({ text, prefix, suffix }),
                    onCommentThreadClick: (threadId) => commentThreads.openThread(threadId),
                    ...writingSelectionActions,
                    ...askCopilotSelectionAction,
                    ...commentAiSelectionActions,
                  }
                : undefined
            }
            workspaceId={workspaceId}
            workspaceSlug={workspaceSlug}
            containerClassName="p-0!"
            projectId={projectId?.toString()}
            displayConfig={{
              fontSize: "small-font",
            }}
            parentClassName="border-none"
          />
        )}
      </div>
    </ActivityCommentCard>
  );
});
