/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * Comment marks inside a collaborative document, server side.
 *
 * A page body is a Yjs document. The `description_html` mirror is only a copy
 * the live server keeps, so a `<mark>` written into it by the API is gone on the
 * next save. A mark therefore has to be made inside the document itself, which
 * is what this module does: it applies a requested range to the shared
 * document, and Yjs converges the change to every editor.
 *
 * Ranges are placed with the same rules as the HTML path (`applyCommentMarkTargets`),
 * so the two surfaces agree on what gets wrapped.
 */

import { getSchema } from "@tiptap/core";
import type { Schema } from "@tiptap/pm/model";
import { updateYFragment, yXmlFragmentToProseMirrorRootNode } from "@tiptap/y-tiptap";
import type * as Y from "yjs";
// plane imports
import {
  applyCommentMarkTargets,
  applyCommentSpotTargets,
  CommentMark,
  CommentSpot,
  CoreEditorExtensionsWithoutProps,
  DocumentEditorExtensionsWithoutProps,
  unknownSchemaExtensions,
} from "@plane/editor/lib";
import type { TPageCommentMarkRequest } from "@plane/editor/lib";
import type { Node as ProseMirrorNode } from "@tiptap/pm/model";

// Same schema the document codecs use, so a body read here has the shape the
// editor edits.
const baseExtensions = [...CoreEditorExtensionsWithoutProps, ...DocumentEditorExtensionsWithoutProps];
const bodySchema = getSchema(baseExtensions);

/**
 * The schema to read a document with: the base schema plus a neutral
 * placeholder for any node/mark the document carries that this build does not
 * know. Without the placeholders y-tiptap drops the unknown content when it
 * reads the document back.
 */
function schemaForDocument(document: Y.Doc, fieldName: string): Schema {
  const placeholders = unknownSchemaExtensions(document, bodySchema, fieldName);
  if (placeholders.length === 0) return bodySchema;
  return getSchema([...baseExtensions, ...placeholders]);
}

export type TCommentMarkOutcome = {
  applied: boolean;
  reason?: "not_found" | "invalid";
};

/** Write a placed document back into the Yjs fragment in one transaction. */
function writeDocument(document: Y.Doc, fragment: Y.XmlFragment, root: ProseMirrorNode, next: ProseMirrorNode): void {
  if (next.eq(root)) return;
  document.transact(() => {
    updateYFragment(document, fragment, next, { mapping: new Map(), isOMark: new Map() });
  });
}

/**
 * Apply one mark request to a live document.
 *
 * Returns whether the mark is now in the document. The write happens in one Yjs
 * transaction, so concurrent edits from other clients merge rather than fight.
 */
export function applyCommentMarkToDocument(
  document: Y.Doc,
  request: TPageCommentMarkRequest,
  fieldName = "default"
): TCommentMarkOutcome {
  if (request.kind === "spot") return applyCommentSpotToDocument(document, request, fieldName);
  if (!request.thread_id || !request.quoted_text) return { applied: false, reason: "invalid" };

  const fragment = document.getXmlFragment(fieldName);
  if (fragment.length === 0) return { applied: false, reason: "not_found" };

  const schema = schemaForDocument(document, fieldName);
  const root = yXmlFragmentToProseMirrorRootNode(fragment, schema);
  const result = applyCommentMarkTargets(
    root,
    schema,
    [{ threadId: request.thread_id, quotedText: request.quoted_text, prefix: request.prefix, suffix: request.suffix }],
    CommentMark.name
  );

  if (!result.applied.includes(request.thread_id)) {
    return { applied: false, reason: "not_found" };
  }
  if (result.doc.eq(root)) {
    // Already marked: the request is a repeat, and that is success.
    return { applied: true };
  }

  writeDocument(document, fragment, root, result.doc);
  return { applied: true };
}

/**
 * Apply one spot request to a live document: a zero-width `comment-spot` node
 * at the gap between prefix and suffix. A spot whose context is gone is left
 * unplaced, never guessed at the end of the document.
 *
 * Returns whether the spot is now in the document. The write happens in one Yjs
 * transaction, so a concurrent edit from another client merges rather than
 * fights, and a repeated request is harmless.
 */
export function applyCommentSpotToDocument(
  document: Y.Doc,
  request: TPageCommentMarkRequest,
  fieldName = "default"
): TCommentMarkOutcome {
  if (!request.thread_id) return { applied: false, reason: "invalid" };
  if (!(request.prefix ?? "").trim() && !(request.suffix ?? "").trim()) {
    return { applied: false, reason: "invalid" };
  }

  const fragment = document.getXmlFragment(fieldName);
  if (fragment.length === 0) return { applied: false, reason: "not_found" };

  const schema = schemaForDocument(document, fieldName);
  const root = yXmlFragmentToProseMirrorRootNode(fragment, schema);
  const result = applyCommentSpotTargets(
    root,
    schema,
    [{ threadId: request.thread_id, quotedText: "", prefix: request.prefix, suffix: request.suffix }],
    CommentSpot.name
  );

  if (!result.applied.includes(request.thread_id)) {
    return { applied: false, reason: "not_found" };
  }
  if (result.doc.eq(root)) {
    // Already placed: the request is a repeat, and that is success.
    return { applied: true };
  }

  writeDocument(document, fragment, root, result.doc);
  return { applied: true };
}
