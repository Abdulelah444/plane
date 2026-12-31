/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { Mark, mergeAttributes } from "@tiptap/core";
// constants
import { CORE_EXTENSIONS } from "@/constants/extension";
// plugins
import { DraftCommentPlugin } from "@/plugins/draft-comment";

export const COMMENT_MARK_ATTRIBUTE = "data-comment-thread-id";

export type CommentMarkOptions = {
  HTMLAttributes: Record<string, unknown>;
  /** Accessible name of a range mark; the host replaces it per thread. */
  ariaLabel: string;
};

declare module "@tiptap/core" {
  interface Commands<ReturnType> {
    [CORE_EXTENSIONS.COMMENT_MARK]: {
      /**
       * Mark the selection as an anchored comment thread.
       */
      setCommentMark: (threadId: string) => ReturnType;
      /**
       * Remove all comment marks (or only one thread's mark) from the selection.
       */
      unsetCommentMark: (threadId?: string) => ReturnType;
      /**
       * Toggle one thread's comment mark on the selection.
       */
      toggleCommentMark: (threadId: string) => ReturnType;
      /**
       * Aliases for callers that treat the mark as a comment rather than a mark.
       */
      setComment: (threadId: string) => ReturnType;
      unsetComment: (threadId?: string) => ReturnType;
      toggleComment: (threadId: string) => ReturnType;
    };
  }
}

export const CommentMark = Mark.create<CommentMarkOptions>({
  name: CORE_EXTENSIONS.COMMENT_MARK,

  // Comment threads can overlap each other, so this mark excludes nothing.
  excludes: "",

  // Typing at the edge of a quote does not silently expand the quote.
  inclusive: false,

  addOptions() {
    return {
      HTMLAttributes: {},
      ariaLabel: "Comment thread",
    };
  },

  addAttributes() {
    return {
      threadId: {
        default: null,
        parseHTML: (element: HTMLElement) => element.getAttribute(COMMENT_MARK_ATTRIBUTE),
        renderHTML: (attributes: { threadId?: string | null }) => {
          if (!attributes.threadId) return {};
          return { [COMMENT_MARK_ATTRIBUTE]: attributes.threadId };
        },
      },
    };
  },

  parseHTML() {
    return [
      {
        tag: "mark",
        getAttrs: (element) => {
          if (typeof element === "string") return false;
          const threadId = element.getAttribute(COMMENT_MARK_ATTRIBUTE);
          if (!threadId) return false;
          return { threadId };
        },
      },
    ];
  },

  renderHTML({ HTMLAttributes }) {
    return [
      "mark",
      mergeAttributes(this.options.HTMLAttributes, HTMLAttributes, {
        role: "button",
        tabindex: "0",
        "aria-label": this.options.ariaLabel,
      }),
      0,
    ];
  },

  addStorage() {
    return {
      markdown: {
        serialize: {
          open: "",
          close: "",
          mixable: true,
          expelEnclosingWhitespace: true,
        },
      },
    };
  },

  addProseMirrorPlugins() {
    // Local-only draft anchors (a quoted range or a caret spot) stay out of the
    // document — and therefore out of the Yjs shared state — until they are posted.
    // The editor instance lets the plugin anchor drafts as Yjs relative positions
    // on a collaborative editor (y-tiptap's whole-document replace breaks a
    // plain ProseMirror mapping).
    return [DraftCommentPlugin(this.editor)];
  },

  addCommands() {
    return {
      setCommentMark:
        (threadId: string) =>
        ({ commands }) => {
          if (!threadId) return false;
          return commands.setMark(this.name, { threadId });
        },
      unsetCommentMark:
        (threadId?: string) =>
        ({ commands, state, dispatch }) => {
          const markType = state.schema.marks[this.name];
          if (!markType) return false;
          if (!threadId) return commands.unsetMark(this.name);
          const mark = markType.create({ threadId });
          if (dispatch) {
            const tr = state.tr.removeMark(state.selection.from, state.selection.to, mark);
            dispatch(tr);
          }
          return true;
        },
      toggleCommentMark:
        (threadId: string) =>
        ({ commands, state }) => {
          if (!threadId) return false;
          const markType = state.schema.marks[this.name];
          if (!markType) return false;
          const mark = markType.create({ threadId });
          const { from, to } = state.selection;
          let hasMark = false;
          state.doc.nodesBetween(from, to, (node) => {
            if (node.isText && mark.isInSet(node.marks)) {
              hasMark = true;
              return false;
            }
            return undefined;
          });
          if (hasMark) return commands.unsetCommentMark(threadId);
          return commands.setCommentMark(threadId);
        },
      setComment:
        (threadId: string) =>
        ({ commands }) =>
          commands.setCommentMark(threadId),
      unsetComment:
        (threadId?: string) =>
        ({ commands }) =>
          commands.unsetCommentMark(threadId),
      toggleComment:
        (threadId: string) =>
        ({ commands }) =>
          commands.toggleCommentMark(threadId),
    };
  },
});

export const CommentMarkExtension = CommentMark;

export { CommentSpot } from "./spot";
export type { CommentSpotOptions } from "./spot";
