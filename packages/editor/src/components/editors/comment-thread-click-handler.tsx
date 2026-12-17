/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect } from "react";
// constants
import { COMMENT_MARK_ATTRIBUTE } from "@/extensions/comment";
// types
import type { TEditorSelectionActions } from "@/types";

/**
 * Resolves a click on a comment-thread highlight in an editor body.
 *
 * Rendered as a no-UI sibling of the editor so the listener is added and
 * removed with it. Shared by every editor that can show comment marks, so a
 * highlight behaves the same in a page, a description and a comment.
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
      const mark = target?.closest<HTMLElement>(`mark[${COMMENT_MARK_ATTRIBUTE}]`);
      const threadId = mark?.getAttribute(COMMENT_MARK_ATTRIBUTE);
      if (threadId) onCommentThreadClick(threadId);
    };
    dom.addEventListener("click", handleClick);
    return () => dom.removeEventListener("click", handleClick);
  }, [editor, onCommentThreadClick]);
  return null;
}
