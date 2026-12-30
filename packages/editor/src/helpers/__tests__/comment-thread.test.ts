/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Editor } from "@tiptap/core";
import { StarterKit } from "@tiptap/starter-kit";
// local imports
import { CommentMark, CommentSpot } from "../../extensions/comment";
import { insertCommentSpotAtSelection, getCommentSpotFromSelection, removeCommentSpot } from "../comment-spot";
import {
  getSelectedPlainText,
  getSelectionContext,
  getCommentThreadAtSelection,
  getCommentThreadLocations,
  getCommentThreadPositions,
  setCommentThreadOnSelection,
  removeCommentThread,
  revealCommentThread,
  setResolvedCommentThreads,
  commentThreadSelector,
  COMMENT_THREAD_RESOLVED_CLASS,
} from "../comment-thread";

let editor: Editor | undefined;

const createEditor = (content = "<p></p>") => {
  editor = new Editor({
    element: document.createElement("div"),
    content,
    extensions: [StarterKit, CommentMark, CommentSpot],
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
  it("lists each thread's first position in the document (marks and spots)", () => {
    const instance = createEditor(
      '<p><mark data-comment-thread-id="r1">one</mark> two <comment-spot data-comment-thread-id="s1"></comment-spot>three <mark data-comment-thread-id="r2">four</mark> <mark data-comment-thread-id="r1">five</mark></p>'
    );
    const positions = getCommentThreadPositions(instance);
    expect(Object.keys(positions).toSorted()).toEqual(["r1", "r2", "s1"]);
    expect(positions.r1).toBeLessThan(positions.s1);
    expect(positions.s1).toBeLessThan(positions.r2);
  });

  it("keeps resolved styling applied while the gutter is hidden", () => {
    const instance = createEditor(
      '<p><mark data-comment-thread-id="r1">a</mark> <mark data-comment-thread-id="r2">b</mark></p>'
    );
    expect(setResolvedCommentThreads(instance, ["r1"])).toBe(1);
    const marks = instance.view.dom.querySelectorAll<HTMLElement>("mark[data-comment-thread-id]");
    expect(marks[0].classList.contains(COMMENT_THREAD_RESOLVED_CLASS)).toBe(true);
    expect(marks[1].classList.contains(COMMENT_THREAD_RESOLVED_CLASS)).toBe(false);
  });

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

  it("captures prefix and suffix around a collapsed caret", () => {
    const instance = createEditor("<p>one two three four five</p>");
    // Position 9 is right before "three".
    instance.commands.setTextSelection(9);
    const { prefix, suffix } = getSelectionContext(instance, 4);
    expect(prefix).toBe("two ");
    expect(suffix).toBe("thre");
  });

  it("treats a spot as a thread everywhere a mark works", () => {
    const instance = createEditor('<p>Before<comment-spot data-comment-thread-id="s-1"></comment-spot> After</p>');
    // The selector covers both shapes.
    expect(commentThreadSelector("s-1")).toContain('comment-spot[data-comment-thread-id="s-1"]');

    // Locations list the spot.
    expect(getCommentThreadLocations(instance).map((entry) => entry.threadId)).toEqual(["s-1"]);

    // Reading the thread at the caret finds the spot (the text starts at 1:
    // "Before" is 1..7, the spot is at 7, " After" starts at 8).
    instance.commands.setTextSelection(8);
    expect(getCommentThreadAtSelection(instance)).toBe("s-1");

    // Resolving dims the spot with the same class.
    expect(setResolvedCommentThreads(instance, ["s-1"])).toBe(1);
    const spot = instance.view.dom.querySelector('comment-spot[data-comment-thread-id="s-1"]');
    expect(spot!.classList.contains(COMMENT_THREAD_RESOLVED_CLASS)).toBe(true);
    setResolvedCommentThreads(instance, []);
    expect(spot!.classList.contains(COMMENT_THREAD_RESOLVED_CLASS)).toBe(false);

    // Revealing finds the spot anchor.
    expect(revealCommentThread(instance, "s-1", "instant")).toBe(true);

    // Removing the thread drops the spot node.
    removeCommentThread(instance, "s-1");
    expect(instance.getHTML()).not.toContain("data-comment-thread-id");
  });

  it("inserts a spot at the caret and hands back its id and context", () => {
    const instance = createEditor("<p>Hello world</p>");
    instance.commands.setTextSelection(6);
    const result = insertCommentSpotAtSelection(instance, "s-9");

    expect(result).toEqual({ threadId: "s-9", prefix: "Hello", suffix: " world" });
    expect(instance.getHTML()).toContain('<comment-spot data-comment-thread-id="s-9"');
    expect(instance.state.doc.textContent).toBe("Hello world");

    // The caret stays next to the marker.
    instance.commands.setTextSelection(7);
    expect(getCommentSpotFromSelection(instance)).toBe("s-9");

    expect(removeCommentSpot(instance, "s-9")).toBe(true);
    expect(instance.getHTML()).not.toContain("data-comment-thread-id");
  });

  it("refuses a caret spot while a range is selected", () => {
    const instance = createEditor("<p>Hello world</p>");
    instance.commands.setTextSelection({ from: 1, to: 6 });
    expect(insertCommentSpotAtSelection(instance, "s-1")).toBeNull();
    expect(instance.getHTML()).not.toContain("data-comment-thread-id");
  });

  it("does not throw when the editor view is not mounted (e.g. while a lock flips editable)", () => {
    // tiptap's unmounted view proxy throws on `view.dom`; a highlight sync that
    // runs at that moment must degrade instead of taking the page down.
    const unmounted = {
      view: {
        get dom(): HTMLElement {
          throw new Error("[tiptap error]: The editor view is not available. Cannot access view['dom'].");
        },
      },
    } as unknown as Editor;

    expect(setResolvedCommentThreads(unmounted, ["t1"])).toBe(0);
    expect(getCommentThreadLocations(unmounted)).toEqual([]);
    expect(revealCommentThread(unmounted, "t1", "instant")).toBe(false);
    expect(removeCommentThread(unmounted, "t1")).toBe(false);
  });
});
