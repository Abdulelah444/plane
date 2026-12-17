/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { getSchema } from "@tiptap/core";
import { Editor } from "@tiptap/core";
import { StarterKit } from "@tiptap/starter-kit";
import { afterEach, describe, expect, it } from "vitest";
// local imports
import { CommentMark } from "@/extensions/comment";
import { applyCommentMarkTargets, commentMarkRuns, documentHasThread } from "../comment-mark-doc";

const schema = getSchema([StarterKit, CommentMark]);
let editor: Editor | undefined;

const docFrom = (content: string) => {
  editor = new Editor({ element: document.createElement("div"), content, extensions: [StarterKit, CommentMark] });
  return editor.state.doc;
};

const markedText = (doc: ReturnType<typeof docFrom>, threadId: string): string => {
  let text = "";
  doc.descendants((node) => {
    if (!node.isText) return;
    if (node.marks.some((mark) => mark.type.name === "comment" && mark.attrs.threadId === threadId)) {
      text += node.text ?? "";
    }
  });
  return text;
};

afterEach(() => {
  editor?.destroy();
  editor = undefined;
});

describe("comment marks on a ProseMirror document", () => {
  it("wraps only the quoted characters", () => {
    const result = applyCommentMarkTargets(docFrom("<p>The release ships Friday at noon.</p>"), schema, [
      { threadId: "t-1", quotedText: "Friday at noon" },
    ]);

    expect(result.applied).toEqual(["t-1"]);
    expect(markedText(result.doc, "t-1")).toBe("Friday at noon");
    expect(result.doc.textContent).toBe("The release ships Friday at noon.");
  });

  it("keeps inline formatting inside the quote", () => {
    const result = applyCommentMarkTargets(docFrom("<p>one <strong>bold quote</strong> after</p>"), schema, [
      { threadId: "t", quotedText: "bold quote" },
    ]);

    expect(markedText(result.doc, "t")).toBe("bold quote");
    let boldMarked = 0;
    result.doc.descendants((node) => {
      if (node.isText && node.marks.some((mark) => mark.type.name === "bold")) boldMarked += 1;
    });
    expect(boldMarked).toBeGreaterThan(0);
  });

  it("reports a quote it cannot find and leaves the document alone", () => {
    const doc = docFrom("<p>Hello world</p>");
    const result = applyCommentMarkTargets(doc, schema, [{ threadId: "t", quotedText: "goodbye" }]);

    expect(result.unplaced).toEqual(["t"]);
    expect(result.doc).toBe(doc);
  });

  it("does not match a quote across a paragraph break", () => {
    const result = applyCommentMarkTargets(docFrom("<p>Hello</p><p>world</p>"), schema, [
      { threadId: "t", quotedText: "Hello world" },
    ]);

    expect(result.unplaced).toEqual(["t"]);
  });

  it("is harmless when the same request is repeated", () => {
    const first = applyCommentMarkTargets(docFrom("<p>Hello world</p>"), schema, [
      { threadId: "t", quotedText: "world" },
    ]);
    const second = applyCommentMarkTargets(first.doc, schema, [{ threadId: "t", quotedText: "world" }]);

    expect(second.applied).toEqual(["t"]);
    expect(second.doc).toBe(first.doc);
    expect(documentHasThread(second.doc, "comment", "t")).toBe(true);
  });

  it("uses the surrounding context to pick the right repeated quote", () => {
    const result = applyCommentMarkTargets(
      docFrom("<p>Friday at noon is when the train ships every Friday at noon and rolls out.</p>"),
      schema,
      [{ threadId: "t", quotedText: "Friday at noon", prefix: "the train ships every ", suffix: " and rolls out." }]
    );

    // The second occurrence carries the context; the first one stays unmarked.
    let firstMarked = false;
    result.doc.descendants((node, pos) => {
      if (pos === 1 && node.isText) firstMarked = node.marks.some((mark) => mark.type.name === "comment");
    });
    expect(firstMarked).toBe(false);
    expect(markedText(result.doc, "t")).toBe("Friday at noon");
  });

  it("places two threads in one pass", () => {
    const result = applyCommentMarkTargets(docFrom("<p>Hello world again</p>"), schema, [
      { threadId: "a", quotedText: "Hello" },
      { threadId: "b", quotedText: "again" },
    ]);

    expect(result.applied).toEqual(["a", "b"]);
    expect(markedText(result.doc, "a")).toBe("Hello");
    expect(markedText(result.doc, "b")).toBe("again");
  });

  it("exposes runs with their offsets so callers can place ranges themselves", () => {
    const runs = commentMarkRuns(docFrom("<p>ab</p><p>cd</p>"));

    expect(runs.map((run) => run.text)).toEqual(["ab", "cd"]);
    // One space stands in for the block boundary.
    expect(runs[1].start).toBe(3);
  });
});
