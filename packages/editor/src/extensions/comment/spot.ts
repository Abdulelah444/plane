/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { mergeAttributes, Node } from "@tiptap/core";
// constants
import { CORE_EXTENSIONS } from "@/constants/extension";
// local imports
import { COMMENT_MARK_ATTRIBUTE } from "./index";

export type CommentSpotOptions = {
  HTMLAttributes: Record<string, unknown>;
  /** Accessible name of the spot glyph; the host replaces it per thread. */
  ariaLabel: string;
};

/**
 * A zero-width comment anchor at the caret.
 *
 * A range comment wraps quoted text in a `mark[data-comment-thread-id]`; a spot
 * has no text to wrap, so it is an inline atom carrying only the thread id. It
 * is the ProseMirror counterpart of the `<comment-spot>` the API stores on a
 * page body, and lives in the same schema on the live server.
 */
declare module "@tiptap/core" {
  interface Commands<ReturnType> {
    [CORE_EXTENSIONS.COMMENT_SPOT]: {
      /**
       * Insert a zero-width `comment-spot` marker for a thread at the caret
       * (or at the start of the current selection).
       */
      insertCommentSpot: (threadId: string) => ReturnType;
    };
  }
}

export const CommentSpot = Node.create<CommentSpotOptions>({
  name: CORE_EXTENSIONS.COMMENT_SPOT,
  group: "inline",
  inline: true,
  atom: true,
  selectable: true,
  draggable: false,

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
        tag: "comment-spot",
        getAttrs: (element) => {
          if (typeof element === "string") return false;
          const threadId = element.getAttribute(COMMENT_MARK_ATTRIBUTE);
          if (!threadId) return false;
          return { threadId };
        },
      },
    ];
  },

  // The bubble glyph is drawn by CSS on the `<comment-spot>` element itself, so
  // the stored HTML stays the exact `<comment-spot data-comment-thread-id>` the
  // API writes and the sanitizer allows.
  renderHTML({ HTMLAttributes }) {
    return [
      "comment-spot",
      mergeAttributes(this.options.HTMLAttributes, HTMLAttributes, {
        role: "button",
        tabindex: "0",
        "aria-label": this.options.ariaLabel,
      }),
    ];
  },

  renderText() {
    return "";
  },

  addStorage() {
    return {
      markdown: {
        serialize: {
          open: "",
          close: "",
          mixable: false,
        },
      },
    };
  },

  addCommands() {
    return {
      insertCommentSpot:
        (threadId: string) =>
        ({ state, commands }) => {
          if (!threadId) return false;
          // A spot is a caret marker: with a range selected, anchor on its start.
          return commands.insertContentAt(state.selection.from, { type: this.name, attrs: { threadId } });
        },
    };
  },
});
