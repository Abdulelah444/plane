/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { Editor } from "@tiptap/core";
import { StarterKit } from "@tiptap/starter-kit";
import { afterEach, describe, expect, it } from "vitest";
// local imports
import { COMMENT_MARK_ATTRIBUTE, CommentMark, CommentSpot } from "../comment";

let editor: Editor | undefined;

const createEditor = (content = "<p></p>") => {
  editor = new Editor({
    element: document.createElement("div"),
    content,
    extensions: [StarterKit, CommentMark, CommentSpot],
  });
  return editor;
};

afterEach(() => {
  editor?.destroy();
  editor = undefined;
});

const spotIds = (instance: Editor): string[] => {
  const ids: string[] = [];
  instance.state.doc.descendants((node) => {
    if (node.type.name === "commentSpot") ids.push((node.attrs.threadId as string) ?? "");
  });
  return ids;
};

describe("comment spot", () => {
  it("parses and serializes the zero-width marker the API stores", () => {
    const instance = createEditor('<p>Before<comment-spot data-comment-thread-id="s-1"></comment-spot> After</p>');

    expect(spotIds(instance)).toEqual(["s-1"]);
    const html = instance.getHTML();
    // The spot carries the anchor id plus button semantics; the stored
    // sanitizer allows role/tabindex/aria-label on the marker.
    expect(html).toContain(`<comment-spot ${COMMENT_MARK_ATTRIBUTE}="s-1"`);
    expect(html).toContain('role="button"');
    expect(html).toContain('tabindex="0"');
    expect(html).toContain('aria-label="Comment thread"');
    // The marker never adds visible text.
    expect(instance.state.doc.textContent).toBe("Before After");
  });

  it("keeps its thread id through a JSON round-trip", () => {
    const instance = createEditor('<p>Before<comment-spot data-comment-thread-id="s-1"></comment-spot> After</p>');
    const restored = createEditor(instance.getJSON() as never);

    expect(spotIds(restored)).toEqual(["s-1"]);
  });

  it("inserts a spot at the caret with the insertCommentSpot command", () => {
    const instance = createEditor("<p>Hello world</p>");
    instance.commands.setTextSelection(6);
    expect(instance.commands.insertCommentSpot("s-2")).toBe(true);

    expect(spotIds(instance)).toEqual(["s-2"]);
    expect(instance.state.doc.textContent).toBe("Hello world");
    // The spot sits between "Hello" and " world".
    let spotPos: number | null = null;
    instance.state.doc.descendants((node, pos) => {
      if (node.type.name === "commentSpot") spotPos = pos;
    });
    expect(instance.state.doc.textBetween(1, spotPos!)).toBe("Hello");
    expect(instance.state.doc.textBetween(spotPos! + 1, instance.state.doc.content.size - 1)).toBe(" world");
  });

  it("renders a range mark as a labelled button too", () => {
    const instance = createEditor('<p><mark data-comment-thread-id="r-1">quoted</mark></p>');
    const html = instance.getHTML();
    expect(html).toContain('role="button"');
    expect(html).toContain('tabindex="0"');
    expect(html).toContain('aria-label="Comment thread"');
  });

  it("does not render a marker for an empty thread id", () => {
    const instance = createEditor("<p>Hello</p>");
    instance.commands.setTextSelection(3);
    expect(instance.commands.insertCommentSpot("")).toBe(false);
    expect(spotIds(instance)).toEqual([]);
  });
});
