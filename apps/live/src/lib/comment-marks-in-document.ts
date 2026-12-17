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
import { updateYFragment, yXmlFragmentToProseMirrorRootNode } from "@tiptap/y-tiptap";
import type * as Y from "yjs";
// plane imports
import {
  applyCommentMarkTargets,
  CommentMark,
  CoreEditorExtensionsWithoutProps,
  DocumentEditorExtensionsWithoutProps,
} from "@plane/editor/lib";
import type { TPageCommentMarkRequest } from "@plane/editor/lib";

// Same schema the document codecs use, so a body read here has the shape the
// editor edits.
const bodySchema = getSchema([...CoreEditorExtensionsWithoutProps, ...DocumentEditorExtensionsWithoutProps]);

export type TCommentMarkOutcome = {
  applied: boolean;
  reason?: "not_found" | "invalid";
};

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
  if (!request.thread_id || !request.quoted_text) return { applied: false, reason: "invalid" };

  const fragment = document.getXmlFragment(fieldName);
  if (fragment.length === 0) return { applied: false, reason: "not_found" };

  const root = yXmlFragmentToProseMirrorRootNode(fragment, bodySchema);
  const result = applyCommentMarkTargets(
    root,
    bodySchema,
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

  document.transact(() => {
    updateYFragment(document, fragment, result.doc, { mapping: new Map(), isOMark: new Map() });
  });
  return { applied: true };
}
