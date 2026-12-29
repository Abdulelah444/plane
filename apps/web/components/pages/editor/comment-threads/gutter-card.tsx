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
// local imports
import { useOptionalPageCommentThreads } from "./provider";
import { PageCommentPanel } from "./panel";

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
