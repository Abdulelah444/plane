/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { afterEach, describe, expect, it } from "vitest";
import { Editor } from "@tiptap/core";
import { StarterKit } from "@tiptap/starter-kit";
// local imports
import { CommentMark, CommentSpot } from "@/extensions/comment";
import {
  DRAFT_COMMENT_CLASS,
  getDraftCommentThreads,
  removeDraftComment,
  setDraftCommentOnSelection,
  setDraftSpotAtCaret,
} from "@/plugins/draft-comment";
import { getDraftCommentAnchor, setCommentMarkOnRange, insertCommentSpotAtPosition } from "@/helpers/comment-thread";

let editor: Editor | undefined;

const createEditor = (content = "<p>one two three</p>") => {
  editor = new Editor({
    element: document.createElement("div"),
    content,
    extensions: [StarterKit, CommentMark, CommentSpot],
  });
  // The DOM fragment must be attached to the document (decorations render there).
  document.body.appendChild(editor.view.dom);
  return editor;
};

afterEach(() => {
  editor?.destroy();
  editor = undefined;
  document.body.innerHTML = "";
});

describe("draft comment decorations", () => {
  it("renders a local range draft and follows an edit before it", () => {
    const instance = createEditor("<p>one two three</p>");
    // "two" is at positions 5-8.
    instance.commands.setTextSelection({ from: 5, to: 8 });
    expect(setDraftCommentOnSelection(instance, "d1")).toBe(true);

    // The draft is a decoration, never written into the document.
    expect(instance.state.doc.firstChild?.textContent).toBe("one two three");
    expect(instance.state.doc.firstChild?.marks).toEqual([]);
    expect(getDraftCommentThreads(instance)).toEqual([{ threadId: "d1", kind: "range", from: 5, to: 8 }]);
    // (A ProseMirror inline decoration draws as a span in the editor DOM, not a comment mark.)
    const decorated = instance.view.dom.querySelector(`.${DRAFT_COMMENT_CLASS}`);
    expect(decorated?.textContent).toBe("two");

    // An edit typed BEFORE the draft shifts its range with the edit.
    instance.chain().insertContentAt(1, "X ").run();
    expect(getDraftCommentThreads(instance)).toEqual([{ threadId: "d1", kind: "range", from: 7, to: 10 }]);
    expect(instance.state.doc.textBetween(7, 10)).toBe("two");

    // A document edit never created a comment mark: the text still has none.
    const marks: unknown[] = [];
    instance.state.doc.descendants((node) => {
      if (node.isText) marks.push(...node.marks);
    });
    expect(marks).toHaveLength(0);

    expect(removeDraftComment(instance, "d1")).toBe(true);
    expect(getDraftCommentThreads(instance)).toEqual([]);
  });

  it("drops a range draft whose text was deleted", () => {
    const instance = createEditor("<p>one two three</p>");
    instance.commands.setTextSelection({ from: 5, to: 8 });
    setDraftCommentOnSelection(instance, "d1");

    instance.chain().deleteRange({ from: 5, to: 8 }).run();
    expect(getDraftCommentThreads(instance)).toEqual([]);
  });

  it("anchors a local spot draft at the caret and posts the real node at its mapped position", () => {
    const instance = createEditor("<p>one two three</p>");
    instance.commands.setTextSelection(5);
    expect(setDraftSpotAtCaret(instance, "s1")).toBe(true);
    expect(getDraftCommentThreads(instance)).toEqual([{ threadId: "s1", kind: "spot", from: 5, to: 5 }]);
    // No spot node exists yet: it is a widget, not a document node.
    const spots: number[] = [];
    instance.state.doc.descendants((node, pos) => {
      if (node.type.name === "commentSpot") spots.push(pos);
    });
    expect(spots).toHaveLength(0);

    // An edit before the caret moves the draft's position with it.
    instance.chain().insertContentAt(1, "X ").run();
    expect(getDraftCommentThreads(instance)).toEqual([{ threadId: "s1", kind: "spot", from: 7, to: 7 }]);

    // Posting writes the real node at the mapped position (never re-found text).
    expect(insertCommentSpotAtPosition(instance, "s1", 7)).toBe(true);
    const posted: number[] = [];
    instance.state.doc.descendants((node, pos) => {
      if (node.type.name === "commentSpot") posted.push(pos);
    });
    expect(posted).toEqual([7]);
    removeDraftComment(instance, "s1");
  });

  it("read the draft's current anchor text and context", () => {
    const instance = createEditor("<p>alpha beta gamma</p>");
    // "alpha" is at 1-6, "gamma" at 12-17.
    instance.commands.setTextSelection({ from: 12, to: 17 });
    setDraftCommentOnSelection(instance, "d1");

    const anchor = getDraftCommentAnchor(instance, "d1");
    expect(anchor).toMatchObject({ threadId: "d1", kind: "range", from: 12, to: 17, quotedText: "gamma" });
    expect(anchor?.prefix).toContain("beta");
    expect(anchor?.suffix).toBe("");

    // Posting writes the persisted mark exactly there.
    setCommentMarkOnRange(instance, "d1", anchor!.from, anchor!.to);
    const marked: string[] = [];
    instance.state.doc.descendants((node) => {
      if (node.isText)
        for (const mark of node.marks) if (mark.type.name === "comment") marked.push(mark.attrs.threadId as string);
    });
    expect(marked).toEqual(["d1"]);
  });
});
