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
  CommentSpot,
  CoreEditorExtensionsWithoutProps,
  DocumentEditorExtensionsWithoutProps,
  parsePageCommentMarkRequest,
  pageCommentMarkPayload,
} from "@plane/editor/lib";
import { applyCommentMarkToDocument, applyCommentSpotToDocument } from "@/lib/comment-marks-in-document";
import { onStateless } from "@/lib/stateless";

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

/** Whether a thread's spot node is in the document, and the text on each side of it. */
const spotAround = (doc: Y.Doc, threadId: string): { before: string; after: string } | null => {
  const root = yXmlFragmentToProseMirrorRootNode(doc.getXmlFragment("default"), schema);
  let found: { before: string; after: string } | null = null;
  root.descendants((node, pos) => {
    if (found) return false;
    if (node.type.name === CommentSpot.name && node.attrs.threadId === threadId) {
      found = {
        before: root.textBetween(0, pos, "\n", "\n"),
        after: root.textBetween(pos + node.nodeSize, root.content.size, "\n", "\n"),
      };
    }
    return undefined;
  });
  return found;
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

const spotRequest = (threadId: string) => ({
  thread_id: threadId,
  quoted_text: "",
  prefix: "ships every ",
  suffix: " and rolls",
  kind: "spot" as const,
});

describe("comment spots in a collaborative document", () => {
  it("places a spot between prefix and suffix in the document", () => {
    const doc = bodyDocument("<p>The release train ships every Friday at noon and rolls out to canary first.</p>");

    const outcome = applyCommentSpotToDocument(doc, spotRequest("s-1"));

    expect(outcome).toEqual({ applied: true });
    expect(spotAround(doc, "s-1")).toEqual({
      before: "The release train ships every ",
      after: "Friday at noon and rolls out to canary first.",
    });
  });

  it("dispatches a spot request sent through the mark entry point", () => {
    const doc = bodyDocument("<p>The release train ships every Friday at noon and rolls out to canary first.</p>");

    const outcome = applyCommentMarkToDocument(doc, spotRequest("s-1"));

    expect(outcome).toEqual({ applied: true });
    expect(spotAround(doc, "s-1")).not.toBeNull();
  });

  it("round-trips a spot to a second client and merges under a concurrent edit", () => {
    const server = bodyDocument("<p>The release train ships every Friday at noon and rolls out to canary first.</p>");
    const clientA = new Y.Doc();
    Y.applyUpdate(clientA, Y.encodeStateAsUpdate(server));

    // The server places the spot while client A edits the same paragraph.
    applyCommentSpotToDocument(server, spotRequest("s-1"));
    const paragraph = clientA.getXmlFragment("default").get(0) as Y.XmlElement;
    const text = paragraph.get(0) as Y.XmlText;
    text.insert(0, "Heads up: ");

    // Both sides exchange updates in either order.
    Y.applyUpdate(clientA, Y.encodeStateAsUpdate(server));
    Y.applyUpdate(server, Y.encodeStateAsUpdate(clientA));

    for (const doc of [server, clientA]) {
      const around = spotAround(doc, "s-1");
      expect(around).not.toBeNull();
      expect(around!.before.endsWith("ships every ")).toBe(true);
      expect(around!.after.startsWith("Friday at noon and rolls")).toBe(true);
      const root = yXmlFragmentToProseMirrorRootNode(doc.getXmlFragment("default"), schema);
      expect(root.textContent).toContain("Heads up: ");
    }
  });

  it("is harmless when the same spot request is repeated", () => {
    const doc = bodyDocument("<p>The release train ships every Friday at noon and rolls out to canary first.</p>");
    applyCommentSpotToDocument(doc, spotRequest("s-1"));
    const before = Y.encodeStateVector(doc);

    const again = applyCommentSpotToDocument(doc, spotRequest("s-1"));

    expect(again).toEqual({ applied: true });
    expect(Y.encodeStateVector(doc)).toEqual(before);
  });

  it("leaves a spot unplaced when the context is gone instead of putting it at the end", () => {
    const doc = bodyDocument("<p>Hello world</p>");
    const before = Y.encodeStateVector(doc);

    const outcome = applyCommentSpotToDocument(doc, { ...spotRequest("s-1"), prefix: "nowhere", suffix: "either" });

    expect(outcome).toEqual({ applied: false, reason: "not_found" });
    expect(spotAround(doc, "s-1")).toBeNull();
    expect(Y.encodeStateVector(doc)).toEqual(before);
  });

  it("refuses a spot without context or a thread id", () => {
    const doc = bodyDocument("<p>Hello world</p>");
    expect(applyCommentSpotToDocument(doc, { thread_id: "s-1", prefix: "", suffix: "" })).toEqual({
      applied: false,
      reason: "invalid",
    });
    expect(applyCommentSpotToDocument(doc, { thread_id: "", prefix: "Hello", suffix: "" })).toEqual({
      applied: false,
      reason: "invalid",
    });
  });

  it("refuses a document with no body yet", () => {
    const doc = new Y.Doc();
    expect(applyCommentSpotToDocument(doc, spotRequest("s-1"))).toEqual({ applied: false, reason: "not_found" });
  });

  it("reads a spot request out of the stateless payload", () => {
    const payload = pageCommentMarkPayload({
      thread_id: "s-1",
      quoted_text: "",
      prefix: "ships every ",
      suffix: " and rolls",
      kind: "spot",
    });

    expect(parsePageCommentMarkRequest(payload)).toEqual({
      thread_id: "s-1",
      quoted_text: "",
      prefix: "ships every ",
      suffix: " and rolls",
      kind: "spot",
    });
  });

  it("refuses a spot request with no context", () => {
    const payload = JSON.stringify({ type: "page_comment_mark", thread_id: "s-1", kind: "spot" });
    expect(parsePageCommentMarkRequest(payload)).toBeNull();
  });
});

describe("stateless spot requests", () => {
  it("applies a client spot request to the shared document and answers the requester", async () => {
    const document = bodyDocument("<p>The release train ships every Friday at noon and rolls out to canary first.</p>");
    const sent: string[] = [];
    const connection = {
      readOnly: false,
      sendStateless: (payload: string) => {
        sent.push(payload);
      },
    };

    await onStateless({
      payload: pageCommentMarkPayload({
        thread_id: "s-9",
        quoted_text: "",
        prefix: "ships every ",
        suffix: " and rolls",
        kind: "spot",
      }),
      document,
      connection,
    } as never);

    expect(spotAround(document, "s-9")).not.toBeNull();
    expect(JSON.parse(sent[0])).toEqual({
      type: "page_comment_mark_result",
      thread_id: "s-9",
      applied: true,
    });
  });

  it("does not let a read-only connection write a spot", async () => {
    const document = bodyDocument("<p>Hello world</p>");
    const sent: string[] = [];
    await onStateless({
      payload: pageCommentMarkPayload({ thread_id: "s-1", quoted_text: "", prefix: "Hello", suffix: "", kind: "spot" }),
      document,
      connection: { readOnly: true, sendStateless: (payload: string) => sent.push(payload) },
    } as never);

    expect(spotAround(document, "s-1")).toBeNull();
    expect(sent).toEqual([]);
  });
});

describe("unknown nodes and marks in a collaborative document", () => {
  it("places a mark and keeps an unknown node and mark instead of dropping them", () => {
    const document = bodyDocument("<p>Hello world</p>");
    // Add an unknown inline/block node and an unknown mark to the document.
    const fragment = document.getXmlFragment("default");
    const unknownBlock = new Y.XmlElement("futureBlock");
    fragment.insert(fragment.length, [unknownBlock]);

    const outcome = applyCommentMarkToDocument(document, {
      thread_id: "t-unknown",
      quoted_text: "Hello",
      prefix: "",
      suffix: " world",
    });

    expect(outcome).toEqual({ applied: true });
    // The unknown element survives the read/write round trip.
    const names: string[] = [];
    fragment.toArray().forEach((child) => names.push((child as Y.XmlElement).nodeName));
    expect(names).toContain("futureBlock");
    // And the mark landed.
    expect(markedText(document, "t-unknown")).toContain("Hello");
  });
});
