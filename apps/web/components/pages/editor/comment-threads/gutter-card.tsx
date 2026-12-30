/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * Host-side body for one gutter card: the thread UI lives in the page comment
 * panel, and the editor only knows how to lay cards out. This bridges the two
 * without the panel importing the editor's gutter or vice versa.
 */

import { observer } from "mobx-react";
// plane imports
import { useTranslation } from "@plane/i18n";
// components
import { CommentCreate } from "@/components/comments/comment-create";
// local imports
import { useOptionalPageCommentThreads } from "./provider";
import { PageCommentPanel } from "./panel";

/**
 * A draft card: the first comment of a thread that has no comments yet. It
 * sits in the margin at its anchor's line with the composer focused; Esc or
 * an empty post drops the draft and its mark.
 */
function PageCommentDraftCard(props: { workspaceSlug: string; projectId: string; pageId: string; threadId: string }) {
  const { workspaceSlug, projectId, pageId, threadId } = props;
  const threads = useOptionalPageCommentThreads();
  const { t } = useTranslation();
  if (!threads) return null;
  const quote = threads.pendingQuotes.find((item) => item.threadId === threadId);
  const pendingSpot = threads.pendingSpot;
  const spot = pendingSpot && pendingSpot.kind === "spot" && pendingSpot.threadId === threadId ? pendingSpot : null;
  return (
    // The composer's own controls handle clicks; keep them from reaching the
    // card/list layers behind the draft.
    // oxlint-disable-next-line jsx-a11y/no-static-element-interactions -- stopPropagation wrapper
    <div
      className="flex flex-col gap-2 p-2.5"
      data-testid="comment-gutter-draft"
      onClick={(event) => event.stopPropagation()}
      onKeyDown={(event) => event.stopPropagation()}
    >
      {quote && (
        <div className="border-l-2 border-strong pl-2 text-body-xs-regular text-secondary" data-testid="draft-quote">
          {quote.text}
        </div>
      )}
      <div className="min-w-0 overflow-hidden">
        <CommentCreate
          workspaceSlug={workspaceSlug}
          entityId={pageId}
          projectId={projectId}
          // oxlint-disable-next-line jsx-a11y/no-autofocus -- a new comment opens focused in the margin
          autoFocus
          onCancel={() => threads.cancelDraft(threadId)}
          submitLabel={t("issue.comments.thread.actions.comment")}
          onSubmit={async (data) => {
            if (quote) {
              const comment = await threads.submitComment(data, {
                target: {
                  kind: "range",
                  threadId,
                  quotedText: quote.text,
                  prefix: quote.prefix,
                  suffix: quote.suffix,
                },
              });
              return comment?.id;
            }
            if (spot) {
              const comment = await threads.submitComment(data, {
                target: { kind: "spot", threadId, prefix: spot.prefix, suffix: spot.suffix },
              });
              return comment?.id;
            }
            return undefined;
          }}
        />
      </div>
    </div>
  );
}

export const PageCommentGutterCard = observer(function PageCommentGutterCard(props: {
  workspaceSlug: string;
  projectId: string;
  pageId: string;
  threadId: string;
}) {
  const { workspaceSlug, projectId, pageId, threadId } = props;
  const threads = useOptionalPageCommentThreads();
  const { t } = useTranslation();
  if (!threads) return null;
  if (threads.isDraftThread(threadId)) {
    return (
      <PageCommentDraftCard workspaceSlug={workspaceSlug} projectId={projectId} pageId={pageId} threadId={threadId} />
    );
  }
  const expanded = threads.expandedThreadId === threadId || threads.activeThreadId === threadId;
  return (
    <PageCommentPanel
      workspaceSlug={workspaceSlug}
      projectId={projectId}
      pageId={pageId}
      disabled={false}
      card={{
        threadId,
        expanded,
        active: threads.activeThreadId === threadId,
        resolved: threads.isThreadResolved(threadId),
        onCollapse: () => threads.collapseThreadCard(),
        onResolve: () => {
          void threads.resolveThread(threadId);
        },
        resolveLabel: t("issue.comments.thread.actions.resolve"),
      }}
    />
  );
});
