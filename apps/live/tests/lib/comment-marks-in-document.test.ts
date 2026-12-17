/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { getSchema } from "@tiptap/core";
import { yXmlFragmentToProseMirrorRootNode } from "@tiptap/y-tiptap";
import * as Y from "yjs";
import { describe, expect, it } from "vitest";
// plane imports
import {
  CommentMark,
  CoreEditorExtensionsWithoutProps,
  DocumentEditorExtensionsWithoutProps,
  parsePageCommentMarkRequest,
  pageCommentMarkPayload,
} from "@plane/editor/lib";
import { applyCommentMarkToDocument } from "@/lib/comment-marks-in-document";

const schema = getSchema([...CoreEditorExtensionsWithoutProps, ...DocumentEditorExtensionsWithoutProps]);

/**
 * Put paragraphs into a fresh document the way the editor's own schema expects:
 * a fragment whose children are the blocks (the fragment *is* the body).
 */
function bodyDocument(html: string): Y.Doc {
  const doc = new Y.Doc();
  const fragment = doc.getXmlFragment("default");
  const blocks = html.match(/<(p|h1)[^>]*>([\s\S]*?)<\/\1>/g) ?? [];
  blocks.forEach((block) => {
    const match = /<(p|h1)[^>]*>([\s\S]*?)<\/\1>/.exec(block);
    if (!match) return;
    const element = new Y.XmlElement(match[1] === "h1" ? "heading" : "paragraph");
    if (match[1] === "h1") element.setAttribute("level", "1");
    const text = new Y.XmlText();
    text.insert(0, match[2]);
    element.insert(0, [text]);
    fragment.insert(fragment.length, [element]);
  });
  return doc;
}

const markedText = (doc: Y.Doc, threadId: string): string => {
  const root = yXmlFragmentToProseMirrorRootNode(doc.getXmlFragment("default"), schema);
  let text = "";
  root.descendants((node) => {
    if (!node.isText) return;
    if (node.marks.some((mark) => mark.type.name === CommentMark.name && mark.attrs.threadId === threadId)) {
      text += node.text ?? "";
    }
  });
  return text;
};

describe("comment marks in a collaborative document", () => {
  it("wraps the quoted range in the document", () => {
    const doc = bodyDocument("<p>The release ships Friday at noon.</p>");

    const outcome = applyCommentMarkToDocument(doc, { thread_id: "t-1", quoted_text: "Friday at noon" });

    expect(outcome.applied).toBe(true);
    expect(markedText(doc, "t-1")).toBe("Friday at noon");
  });

  it("reports a quote the document no longer has", () => {
    const doc = bodyDocument("<p>The release ships Friday at noon.</p>");

    const outcome = applyCommentMarkToDocument(doc, { thread_id: "t-1", quoted_text: "Monday" });

    expect(outcome).toEqual({ applied: false, reason: "not_found" });
  });

  it("survives the round trip to a second client, and concurrent edits merge", () => {
    const server = bodyDocument("<p>The release ships Friday at noon.</p>");
    const clientA = new Y.Doc();
    Y.applyUpdate(clientA, Y.encodeStateAsUpdate(server));

    // The server places the mark while client A edits the same paragraph.
    applyCommentMarkToDocument(server, { thread_id: "t-1", quoted_text: "Friday at noon" });
    const paragraph = clientA.getXmlFragment("default").get(0) as Y.XmlElement;
    const text = paragraph.get(0) as Y.XmlText;
    text.insert(0, "Heads up: ");

    // Both sides exchange updates in either order.
    Y.applyUpdate(clientA, Y.encodeStateAsUpdate(server));
    Y.applyUpdate(server, Y.encodeStateAsUpdate(clientA));

    for (const doc of [server, clientA]) {
      expect(markedText(doc, "t-1")).toBe("Friday at noon");
      const root = yXmlFragmentToProseMirrorRootNode(doc.getXmlFragment("default"), schema);
      expect(root.textContent).toBe("Heads up: The release ships Friday at noon.");
    }
  });

  it("keeps a mark placed concurrently by two clients", () => {
    const server = bodyDocument("<p>Hello world again</p>");
    const clientA = new Y.Doc();
    const clientB = new Y.Doc();
    Y.applyUpdate(clientA, Y.encodeStateAsUpdate(server));
    Y.applyUpdate(clientB, Y.encodeStateAsUpdate(server));

    // Two marks land on the server back to back; both are kept.
    applyCommentMarkToDocument(server, { thread_id: "a", quoted_text: "Hello" });
    applyCommentMarkToDocument(server, { thread_id: "b", quoted_text: "again" });
    Y.applyUpdate(clientA, Y.encodeStateAsUpdate(server));
    Y.applyUpdate(clientB, Y.encodeStateAsUpdate(server));

    expect(markedText(clientA, "a")).toBe("Hello");
    expect(markedText(clientA, "b")).toBe("again");
    expect(markedText(clientB, "a")).toBe("Hello");
    expect(markedText(clientB, "b")).toBe("again");
  });

  it("is harmless when the same mark request is repeated", () => {
    const doc = bodyDocument("<p>Hello world</p>");
    applyCommentMarkToDocument(doc, { thread_id: "t", quoted_text: "world" });
    const before = Y.encodeStateVector(doc);

    const again = applyCommentMarkToDocument(doc, { thread_id: "t", quoted_text: "world" });

    expect(again.applied).toBe(true);
    expect(Y.encodeStateVector(doc)).toEqual(before);
  });

  it("reads a mark request out of the stateless payload", () => {
    const payload = pageCommentMarkPayload({ thread_id: "t", quoted_text: "Friday", prefix: "a ", suffix: " b" });

    expect(parsePageCommentMarkRequest(payload)).toEqual({
      thread_id: "t",
      quoted_text: "Friday",
      prefix: "a ",
      suffix: " b",
    });
  });

  it("only recognises its own stateless message", () => {
    expect(parsePageCommentMarkRequest(JSON.stringify({ type: "lock" }))).toBeNull();
    expect(parsePageCommentMarkRequest(JSON.stringify({ type: "force_close" }))).toBeNull();
    expect(parsePageCommentMarkRequest("not json")).toBeNull();
  });

  it("refuses a document with no body yet", () => {
    const doc = new Y.Doc();
    expect(applyCommentMarkToDocument(doc, { thread_id: "t", quoted_text: "x" })).toEqual({
      applied: false,
      reason: "not_found",
    });
  });
});
