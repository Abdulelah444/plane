/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * Two editors bound to the same synced Y.Doc (as two people on a page): a
 * draft is local, but its anchor must survive the other person's edits.
 * y-tiptap applies every remote change as one `replace(0, size, …)` of the
 * whole document, so a plain ProseMirror mapping cannot be trusted — the
 * anchor has to live in Yjs relative positions.
 */

import { afterEach, describe, expect, it } from "vitest";
import { Editor } from "@tiptap/core";
import { StarterKit } from "@tiptap/starter-kit";
import { Collaboration } from "@tiptap/extension-collaboration";
import * as Y from "yjs";
// local imports
import { CommentMark, CommentSpot } from "@/extensions/comment";
import {
  DRAFT_COMMENT_CLASS,
  getDraftCommentThreads,
  removeDraftComment,
  setDraftCommentOnSelection,
  setDraftSpotAtCaret,
} from "@/plugins/draft-comment";
import { getDraftCommentAnchor } from "@/helpers/comment-thread";

const editors: Editor[] = [];
const docs: Y.Doc[] = [];

/** Two editors sharing one Y.Doc (the local edits are applied to the other doc). */
const twoEditors = (content = "<p>alpha target beta target gamma</p>") => {
  const docA = new Y.Doc();
  const docB = new Y.Doc();
  docs.push(docA, docB);
  docA.on("update", (update: Uint8Array, origin: unknown) => {
    if (origin !== "sync") Y.applyUpdate(docB, update, "sync");
  });
  docB.on("update", (update: Uint8Array, origin: unknown) => {
    if (origin !== "sync") Y.applyUpdate(docA, update, "sync");
  });
  const make = (doc: Y.Doc) => {
    const editor = new Editor({
      element: document.createElement("div"),
      extensions: [
        StarterKit.configure({ undoRedo: false }),
        CommentMark,
        CommentSpot,
        Collaboration.configure({ document: doc, field: "default" }),
      ],
    });
    editors.push(editor);
    return editor;
  };
  const a = make(docA);
  const b = make(docB);
  // Seed both with the same initial content through the Y.Doc (A types it, B syncs).
  a.commands.setContent(content);
  return { a, b, docA, docB };
};

afterEach(() => {
  editors.splice(0).forEach((editor) => editor.destroy());
  docs.splice(0).forEach((doc) => doc.destroy());
});

/** Select `needle`'s occurrences in the editor and return [from, to] of the chosen one. */
const rangeOf = (editor: Editor, needle: string, occurrence = 0): { from: number; to: number } => {
  let found: { from: number; to: number } | null = null;
  let seen = 0;
  editor.state.doc.descendants((node, pos) => {
    if (found || !node.isText) return undefined;
    const text = node.text ?? "";
    let index = text.indexOf(needle);
    while (index !== -1) {
      if (seen === occurrence) {
        found = { from: pos + index, to: pos + index + needle.length };
        return false;
      }
      seen += 1;
      index = text.indexOf(needle, index + 1);
    }
    return undefined;
  });
  if (!found) throw new Error(`"${needle}" #${occurrence} not found`);
  return found;
};

const dragDraft = (editor: Editor, threadId: string, needle: string, occurrence = 0) => {
  const { from, to } = rangeOf(editor, needle, occurrence);
  editor.commands.setTextSelection({ from, to });
  expect(setDraftCommentOnSelection(editor, threadId)).toBe(true);
};

describe("draft anchors survive remote changes (Yjs)", () => {
  it("a remote edit BEFORE a range draft moves the draft's position with it", () => {
    const { a, b } = twoEditors();
    // "target" #1 is the second occurrence of the words; the draft covers it.
    dragDraft(a, "d1", "target", 1);
    expect(getDraftCommentThreads(a)[0]).toMatchObject({ threadId: "d1", kind: "range" });

    // B types at the start of the paragraph: an edit BEFORE the draft.
    b.commands.insertContentAt(1, "REMOTE ");
    // A must still anchor the words "target" (the second one), not collapse.
    const anchor = getDraftCommentAnchor(a, "d1");
    expect(anchor, "draft lost after a remote edit before it").not.toBeNull();
    expect(anchor?.quotedText).toBe("target");
    expect(anchor?.prefix).toContain("beta");
    // And it is still the SECOND "target", exactly where B's edit left it.
    const expected = rangeOf(a, "target", 1);
    expect({ from: anchor?.from, to: anchor?.to }).toEqual(expected);
  });

  it("a remote edit INSIDE a range draft keeps the draft on the same range (the words stay covered)", () => {
    const { a, b } = twoEditors("<p>alpha target beta</p>");
    dragDraft(a, "d1", "target");
    // B types inside the word.
    const inside = rangeOf(b, "target");
    b.commands.insertContentAt(inside.from + 2, "ZZ");
    // The draft stays anchored where the range was: it covers "taZZrget".
    const anchor = getDraftCommentAnchor(a, "d1");
    expect(anchor).not.toBeNull();
    expect(anchor?.quotedText).toContain("target".slice(0, 2));
    expect(anchor?.quotedText).toContain("ZZ");
    expect(anchor?.quotedText).toContain("target".slice(2));
  });

  it("a remote edit AFTER a range draft leaves it on its words", () => {
    const { a, b } = twoEditors();
    dragDraft(a, "d1", "beta");
    const after = rangeOf(b, "target", 1);
    b.commands.insertContentAt(after.to, " MORE");
    const anchor = getDraftCommentAnchor(a, "d1");
    expect(anchor).not.toBeNull();
    expect(anchor?.quotedText).toBe("beta");
    expect({ from: anchor?.from, to: anchor?.to }).toEqual(rangeOf(a, "beta"));
  });

  it("a report spot survives remote edits before it, and the draft is present in A's doc (not B's)", () => {
    const { a, b } = twoEditors("<p>alpha beta gamma</p>");
    // Caret after "beta" (inside the paragraph).
    const beta = rangeOf(a, "beta");
    a.commands.setTextSelection(beta.to);
    expect(setDraftSpotAtCaret(a, "s1")).toBe(true);

    // B inserts before the caret and after it.
    b.commands.insertContentAt(1, "REMOTE ");
    b.commands.insertContentAt(rangeOf(b, "gamma").from, "IN ");
    const anchor = getDraftCommentAnchor(a, "s1");
    expect(anchor, "spot draft lost after remote edits").not.toBeNull();
    expect(anchor?.kind).toBe("spot");
    // The caret is still right after "beta" in A's document (context windows end
    // at block boundaries: prefix is the paragraph up to the caret, suffix the
    // paragraph after it).
    expect(anchor?.prefix.endsWith("beta")).toBe(true);
    // Context windows stop at block boundaries; here it is one paragraph, so the
    // suffix resumes where the prefix window ended (not necessarily at the caret).
    expect(anchor?.suffix).toContain("IN ");
    expect(anchor?.suffix).toContain("gamma");
    // The draft is local: B's document carries no draft decoration.
    expect(b.view.dom.querySelector(`.${DRAFT_COMMENT_CLASS}`)).toBeNull();
    expect(getDraftCommentThreads(b)).toEqual([]);
  });

  it("a local edit before the draft still moves it (the ProseMirror mapping path)", () => {
    const { a } = twoEditors("<p>alpha target beta</p>");
    dragDraft(a, "d1", "target");
    a.commands.insertContentAt(1, "X ");
    const anchor = getDraftCommentAnchor(a, "d1");
    expect(anchor).not.toBeNull();
    expect(anchor?.quotedText).toBe("target");
    expect({ from: anchor?.from, to: anchor?.to }).toEqual(rangeOf(a, "target"));
  });
});

describe("draft anchor edge cases", () => {
  it("typing at the right edge of a range draft does not extend it (assoc -1)", () => {
    const { a } = twoEditors("<p>alpha target beta</p>");
    dragDraft(a, "d1", "target");
    const { to } = rangeOf(a, "target");
    // Put the caret exactly at the end of the draft and type.
    a.commands.setTextSelection(to);
    a.commands.insertContent("X");
    const anchor = getDraftCommentAnchor(a, "d1");
    expect(anchor).not.toBeNull();
    // "target" is covered; the typed "X" right after it is not part of the draft.
    expect(anchor?.quotedText).toBe("target");
    expect({ from: anchor?.from, to: anchor?.to }).toEqual(rangeOf(a, "target"));
  });

  it("the draft spot widget does not carry the real thread attribute", () => {
    const { a } = twoEditors("<p>alpha beta gamma</p>");
    a.commands.setTextSelection(rangeOf(a, "beta").to);
    expect(setDraftSpotAtCaret(a, "s1")).toBe(true);
    const widget = a.view.dom.querySelector("[data-draft-spot-id]");
    expect(widget).not.toBeNull();
    // A draft must never be counted as a real thread through the real attribute.
    expect(a.view.dom.querySelector('[data-comment-thread-id="s1"]')).toBeNull();
    expect(widget?.hasAttribute("data-comment-thread-id")).toBe(false);
    removeDraftComment(a, "s1");
  });
});
