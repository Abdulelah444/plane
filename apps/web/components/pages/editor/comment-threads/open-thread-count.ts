/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import useSWR from "swr";
// plane imports
import type { TPageComment } from "@plane/types";
// services
import { PageCommentService } from "@/services/page";

const pageCommentService = new PageCommentService();

/** SWR key for a page's open-thread count (used by the module Page tab label). */
export const pageOpenThreadCountKey = (workspaceSlug: string, projectId: string, pageId: string) =>
  `PAGE_COMMENT_OPEN_COUNT_${workspaceSlug}_${projectId}_${pageId}`;

/**
 * Count the page's unresolved threads, anchored and general discussion alike.
 * A thread is a comment with anchors (one per anchor) or an unanchored comment
 * carrying its own `thread_id`.
 */
export function countOpenPageThreads(comments: TPageComment[]): number {
  const resolvedByThread = new Map<string, boolean>();
  for (const comment of comments) {
    const anchors = comment.anchors ?? [];
    const threadIds =
      anchors.length > 0 ? anchors.map((anchor) => anchor.thread_id) : comment.thread_id ? [comment.thread_id] : [];
    for (const threadId of threadIds) {
      if (!threadId) continue;
      const resolved =
        anchors.length > 0
          ? anchors.some((anchor) => anchor.thread_id === threadId && Boolean(anchor.resolved_at))
          : Boolean(comment.resolved_at);
      resolvedByThread.set(threadId, Boolean(resolvedByThread.get(threadId)) || Boolean(resolved));
    }
  }
  let open = 0;
  resolvedByThread.forEach((resolved) => {
    if (!resolved) open += 1;
  });
  return open;
}

/** The open-thread count for a page, fetched for surfaces outside the page's comment provider. */
export function usePageOpenThreadCount(
  workspaceSlug: string,
  projectId: string,
  pageId: string | null | undefined
): number {
  const key = pageId ? pageOpenThreadCountKey(workspaceSlug, projectId, pageId) : null;
  const { data } = useSWR(key, async () => {
    if (!pageId) return 0;
    try {
      const comments = await pageCommentService.fetchComments(workspaceSlug, projectId, pageId);
      return countOpenPageThreads(comments);
    } catch {
      return 0;
    }
  });
  return data ?? 0;
}

/** SWR key for a page's unread-comment count (the badge on the page and its Comments button). */
export const pageUnreadCountKey = (workspaceSlug: string, projectId: string, pageId: string) =>
  `PAGE_COMMENT_UNREAD_COUNT_${workspaceSlug}_${projectId}_${pageId}`;

/** The current user's unread comment count for a page, from the notification system. */
export function usePageUnreadCount(
  workspaceSlug: string | undefined,
  projectId: string | undefined,
  pageId: string | null | undefined
): number {
  const key = pageId && workspaceSlug && projectId ? pageUnreadCountKey(workspaceSlug, projectId, pageId) : null;
  const { data } = useSWR(key, async () => {
    if (!pageId || !workspaceSlug || !projectId) return 0;
    try {
      const { count } = await pageCommentService.fetchUnreadThreads(workspaceSlug, projectId, pageId);
      return count;
    } catch {
      return 0;
    }
  });
  return data ?? 0;
}
