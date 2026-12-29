/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { Editor } from "@tiptap/core";
import { StarterKit } from "@tiptap/starter-kit";
import { afterEach, describe, expect, it } from "vitest";
// local imports
import { CommentMark, COMMENT_MARK_ATTRIBUTE } from "../comment";

let editor: Editor | undefined;

const createEditor = (content = "<p></p>") => {
  editor = new Editor({
    element: document.createElement("div"),
    content,
    extensions: [StarterKit, CommentMark],
  });
  return editor;
};

afterEach(() => {
  editor?.destroy();
  editor = undefined;
});

const markedText = (instance: Editor, threadId: string): string => {
  let text = "";
  instance.state.doc.descendants((node) => {
    if (!node.isText) return;
    const hasMark = node.marks.some((mark) => mark.type.name === "comment" && mark.attrs.threadId === threadId);
    if (hasMark) text += node.text ?? "";
  });
  return text;
};

describe("comment mark", () => {
  it("serializes the thread id the API sanitizer allows", () => {
    const instance = createEditor("<p>Before quote After</p>");
    instance.commands.setTextSelection({ from: 8, to: 13 });
    expect(instance.commands.setCommentMark("thread-1")).toBe(true);

    const html = instance.getHTML();
    // The mark carries the anchor id and button semantics; the API sanitizer
    // allows role/tabindex/aria-label on comment marks.
    expect(html).toContain(`<mark ${COMMENT_MARK_ATTRIBUTE}="thread-1"`);
    expect(html).toContain('role="button"');
    expect(html).toContain('tabindex="0"');
    expect(html).toContain(">quote</mark>");
  });

  it("parses its own HTML back into a comment mark", () => {
    const instance = createEditor('<p>Before <mark data-comment-thread-id="thread-1">quote</mark> After</p>');

    expect(markedText(instance, "thread-1")).toBe("quote");
  });

  it("keeps its thread id through a JSON round-trip", () => {
    const instance = createEditor('<p>Before <mark data-comment-thread-id="thread-1">quote</mark> After</p>');
    const json = instance.getJSON();
    const restored = createEditor(json as never);

    expect(markedText(restored, "thread-1")).toBe("quote");
  });

  it("allows overlapping marks from different comment threads", () => {
    const instance = createEditor("<p>Hello world</p>");
    instance.commands.setTextSelection({ from: 1, to: 9 });
    instance.commands.setCommentMark("thread-a");
    instance.commands.setTextSelection({ from: 4, to: 12 });
    instance.commands.setCommentMark("thread-b");

    expect(markedText(instance, "thread-a")).toBe("Hello wo");
    expect(markedText(instance, "thread-b")).toBe("lo world");

    let overlapHasBoth = false;
    instance.state.doc.descendants((node) => {
      if (!node.isText) return;
      const ids = new Set(node.marks.filter((mark) => mark.type.name === "comment").map((mark) => mark.attrs.threadId));
      if (ids.has("thread-a") && ids.has("thread-b")) overlapHasBoth = true;
    });
    expect(overlapHasBoth).toBe(true);

    // Both marks survive HTML serialization and re-parsing.
    const reloaded = createEditor(instance.getHTML());
    expect(markedText(reloaded, "thread-a")).toBe("Hello wo");
    expect(markedText(reloaded, "thread-b")).toBe("lo world");
  });

  it("survives edits before, inside and after the quote", () => {
    const instance = createEditor('<p>Before <mark data-comment-thread-id="t">quote</mark> After</p>');

    // Edit before the quote.
    instance.commands.insertContentAt(1, "Intro ");
    expect(markedText(instance, "t")).toBe("quote");

    // Edit inside the quote: new text is inside the quoted range.
    const quoteStart = instance.state.doc.textContent.indexOf("quote") + 1;
    instance.commands.setTextSelection(quoteStart + 2);
    instance.commands.insertContent("XX");
    expect(markedText(instance, "t")).toBe("quXXote");

    // Edit after the quote (at the end of the paragraph): it is not marked.
    const docEnd = instance.state.doc.content.size - 1;
    instance.commands.setTextSelection(docEnd);
    instance.commands.insertContent(" tail");
    expect(markedText(instance, "t")).toBe("quXXote");
    expect(instance.state.doc.textContent).toContain("tail");
  });

  it("removes only the requested thread's mark", () => {
    const instance = createEditor("<p>Hello world</p>");
    instance.commands.setTextSelection({ from: 1, to: 9 });
    instance.commands.setCommentMark("thread-a");
    instance.commands.setTextSelection({ from: 4, to: 12 });
    instance.commands.setCommentMark("thread-b");

    instance.commands.setTextSelection({ from: 1, to: 12 });
    instance.commands.unsetCommentMark("thread-a");

    expect(markedText(instance, "thread-a")).toBe("");
    expect(markedText(instance, "thread-b")).toBe("lo world");
  });
});
