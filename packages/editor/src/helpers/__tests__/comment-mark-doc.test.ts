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
import { CommentMark, CommentSpot } from "@/extensions/comment";
import {
  applyCommentMarkTargets,
  applyCommentSpotTargets,
  commentMarkRuns,
  documentHasSpot,
  documentHasThread,
  findSpotGap,
} from "../comment-mark-doc";

const schema = getSchema([StarterKit, CommentMark, CommentSpot]);
let editor: Editor | undefined;

const docFrom = (content: string) => {
  editor = new Editor({
    element: document.createElement("div"),
    content,
    extensions: [StarterKit, CommentMark, CommentSpot],
  });
  return editor.state.doc;
};

/** The visible text before the first spot for a thread, and after it. */
const spotAround = (doc: ReturnType<typeof docFrom>, threadId: string): { before: string; after: string } | null => {
  let result: { before: string; after: string } | null = null;
  doc.descendants((node, pos) => {
    if (result) return false;
    if (node.type.name === "commentSpot" && node.attrs.threadId === threadId) {
      result = {
        before: doc.textBetween(0, pos, "\n", "\n"),
        after: doc.textBetween(pos + node.nodeSize, doc.content.size, "\n", "\n"),
      };
    }
    return undefined;
  });
  return result;
};

const spotIds = (doc: ReturnType<typeof docFrom>): string[] => {
  const ids: string[] = [];
  doc.descendants((node) => {
    if (node.type.name === "commentSpot") ids.push(node.attrs.threadId as string);
  });
  return ids;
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

describe("comment spots on a ProseMirror document", () => {
  const BODY = "The release train ships every Friday at noon and rolls out to canary first.";

  it("places a spot at the gap between prefix and suffix", () => {
    const result = applyCommentSpotTargets(docFrom(`<p>${BODY}</p>`), schema, [
      { threadId: "s-1", quotedText: "", prefix: "ships every ", suffix: " and rolls" },
    ]);

    expect(result.applied).toEqual(["s-1"]);
    expect(result.unplaced).toEqual([]);
    expect(documentHasSpot(result.doc, "commentSpot", "s-1")).toBe(true);
    expect(spotAround(result.doc, "s-1")).toEqual({
      before: "The release train ships every ",
      after: "Friday at noon and rolls out to canary first.",
    });
    // Zero-width: the visible text never changes.
    expect(result.doc.textContent).toBe(BODY);
  });

  it("is harmless when the same spot request is repeated", () => {
    const first = applyCommentSpotTargets(docFrom(`<p>${BODY}</p>`), schema, [
      { threadId: "s-1", quotedText: "", prefix: "ships every ", suffix: " and rolls" },
    ]);
    const second = applyCommentSpotTargets(first.doc, schema, [
      { threadId: "s-1", quotedText: "", prefix: "ships every ", suffix: " and rolls" },
    ]);

    expect(second.applied).toEqual(["s-1"]);
    expect(second.doc).toBe(first.doc);
    expect(spotIds(second.doc)).toEqual(["s-1"]);
  });

  it("leaves a spot unplaced when the context is gone instead of putting it at the end", () => {
    const doc = docFrom("<p>Hello world</p>");
    const result = applyCommentSpotTargets(doc, schema, [
      { threadId: "s-1", quotedText: "", prefix: "nowhere", suffix: "either" },
    ]);

    expect(result.applied).toEqual([]);
    expect(result.unplaced).toEqual(["s-1"]);
    expect(result.doc).toBe(doc);
    expect(spotAround(result.doc, "s-1")).toBeNull();
  });

  it("reports a target with no context or no id as unplaced instead of crashing", () => {
    const doc = docFrom("<p>Hello world</p>");
    const result = applyCommentSpotTargets(doc, schema, [
      { threadId: "s-empty", quotedText: "", prefix: "  ", suffix: "" },
      { threadId: "", quotedText: "", prefix: "Hello", suffix: "" },
    ]);

    expect(result.applied).toEqual([]);
    expect(result.unplaced).toEqual(["s-empty", ""]);
    expect(result.doc).toBe(doc);
  });

  it("uses the surrounding context to pick the right repeated spot", () => {
    const html = "<p>alpha one two alpha one three</p>";
    const result = applyCommentSpotTargets(docFrom(html), schema, [
      { threadId: "s-1", quotedText: "", prefix: "alpha one ", suffix: "three" },
    ]);

    expect(spotAround(result.doc, "s-1")).toEqual({ before: "alpha one two alpha one ", after: "three" });
  });

  it("picks the best gap in the shared helper", () => {
    // The second "alpha one " ends at 24, right before "three".
    expect(findSpotGap("alpha one two alpha one three", "alpha one ", "three")).toBe(24);
    expect(findSpotGap("hello", "missing", "gone")).toBeNull();
  });

  it("leaves a spot unplaced on a single empty paragraph when no context matches", () => {
    const result = applyCommentSpotTargets(docFrom("<p></p>"), schema, [
      { threadId: "s-1", quotedText: "", prefix: "", suffix: "anything" },
    ]);

    expect(result.applied).toEqual([]);
    expect(result.unplaced).toEqual(["s-1"]);
    expect(documentHasSpot(result.doc, "commentSpot", "s-1")).toBe(false);
  });
});
