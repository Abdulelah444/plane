/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Editor } from "@tiptap/core";
import { StarterKit } from "@tiptap/starter-kit";
// local imports
import { CommentMark } from "../../extensions/comment";
import {
  getSelectedPlainText,
  getSelectionContext,
  getCommentThreadAtSelection,
  setCommentThreadOnSelection,
  removeCommentThread,
  setResolvedCommentThreads,
  COMMENT_THREAD_RESOLVED_CLASS,
} from "../comment-thread";

let editor: Editor | undefined;

const createEditor = (content = "<p></p>") => {
  editor = new Editor({
    element: document.createElement("div"),
    content,
    extensions: [StarterKit, CommentMark],
  });
  return editor;
};

beforeEach(() => {
  // `scrollIntoView` / timers used by some helpers need a DOM; stub them.
  window.HTMLElement.prototype.scrollIntoView = vi.fn();
});

afterEach(() => {
  editor?.destroy();
  editor = undefined;
});

describe("comment-thread helpers", () => {
  it("returns the plain text of the selection", () => {
    const instance = createEditor("<p>Hello world</p>");
    instance.commands.setTextSelection({ from: 1, to: 6 });
    expect(getSelectedPlainText(instance)).toBe("Hello");
  });

  it("returns empty string for a collapsed selection", () => {
    const instance = createEditor("<p>Hello world</p>");
    instance.commands.setTextSelection(2);
    expect(getSelectedPlainText(instance)).toBe("");
  });

  it("captures prefix and suffix around the selection", () => {
    const instance = createEditor("<p>one two three four five</p>");
    instance.commands.setTextSelection({ from: 4, to: 7 });
    const { prefix, suffix } = getSelectionContext(instance, 16);
    expect(prefix).toContain("one");
    expect(suffix).toContain("four");
  });

  it("applies and reads a comment thread mark on the selection", () => {
    const instance = createEditor("<p>Hello world</p>");
    instance.commands.setTextSelection({ from: 1, to: 6 });
    expect(setCommentThreadOnSelection(instance, "thread-1")).toBe(true);
    expect(getCommentThreadAtSelection(instance)).toBe("thread-1");
  });

  it("removes a thread mark from the whole document", () => {
    const instance = createEditor('<p>Before <mark data-comment-thread-id="t">quote</mark> After</p>');
    expect(getCommentThreadAtSelection(instance)).toBeNull();
    removeCommentThread(instance, "t");
    const html = instance.getHTML();
    expect(html).not.toContain("data-comment-thread-id");
  });

  it("returns null when the selection is not in a thread", () => {
    const instance = createEditor("<p>Hello world</p>");
    instance.commands.setTextSelection({ from: 1, to: 3 });
    expect(getCommentThreadAtSelection(instance)).toBeNull();
  });

  it("adds and removes the resolved class on matching marks", () => {
    const instance = createEditor(
      '<p><mark data-comment-thread-id="t1">a</mark> <mark data-comment-thread-id="t2">b</mark></p>'
    );
    const dom = instance.view.dom;
    const mark1 = dom.querySelector('mark[data-comment-thread-id="t1"]');
    expect(mark1).toBeTruthy();

    setResolvedCommentThreads(instance, ["t1"]);
    expect(mark1!.classList.contains(COMMENT_THREAD_RESOLVED_CLASS)).toBe(true);
    expect(
      dom.querySelector('mark[data-comment-thread-id="t2"]')!.classList.contains(COMMENT_THREAD_RESOLVED_CLASS)
    ).toBe(false);

    setResolvedCommentThreads(instance, []);
    expect(mark1!.classList.contains(COMMENT_THREAD_RESOLVED_CLASS)).toBe(false);
  });
});
