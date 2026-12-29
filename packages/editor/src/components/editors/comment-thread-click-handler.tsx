/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect } from "react";
// constants
import { COMMENT_MARK_ATTRIBUTE } from "@/extensions/comment";
// helpers
import { revealCommentThread } from "@/helpers/comment-thread";
// types
import type { TEditorSelectionActions } from "@/types";

/**
 * Resolves a click on a comment-thread highlight (a quoted range mark or a
 * zero-width spot) in an editor body.
 *
 * Rendered as a no-UI sibling of the editor so the listener is added and
 * removed with it. Shared by every editor that can show comment marks, so a
 * highlight behaves the same in a page, a description and a comment: the host
 * is told which thread was clicked and the anchor is flashed in place, without
 * opening a dialog or taking over the page's scroll.
 */
export function CommentThreadClickHandler({
  editor,
  onCommentThreadClick,
}: {
  editor: import("@tiptap/core").Editor;
  onCommentThreadClick: NonNullable<TEditorSelectionActions["onCommentThreadClick"]>;
}) {
  useEffect(() => {
    if (editor.isDestroyed) return;
    const dom = editor.view.dom;
    const handleClick = (event: MouseEvent) => {
      const target = event.target as HTMLElement | null;
      const anchor = target?.closest<HTMLElement>(`[${COMMENT_MARK_ATTRIBUTE}]`);
      const threadId = anchor?.getAttribute(COMMENT_MARK_ATTRIBUTE);
      if (!anchor || !threadId) return;
      if (anchor.tagName !== "MARK" && anchor.tagName !== "COMMENT-SPOT") return;
      onCommentThreadClick(threadId);
      revealCommentThread(editor, threadId);
    };
    dom.addEventListener("click", handleClick);
    return () => dom.removeEventListener("click", handleClick);
  }, [editor, onCommentThreadClick]);
  return null;
}
