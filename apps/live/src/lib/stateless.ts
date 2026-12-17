/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { onStatelessPayload } from "@hocuspocus/server";
import {
  DocumentCollaborativeEvents,
  PAGE_COMMENT_MARK_RESULT_EVENT,
  parsePageCommentMarkRequest,
} from "@plane/editor/lib";
import type { TDocumentEventsServer, TPageCommentMarkResult } from "@plane/editor/lib";
// lib
import { applyCommentMarkToDocument } from "./comment-marks-in-document";

/**
 * Handle a stateless message.
 *
 * Two kinds arrive here:
 *
 * * a page event (lock, archive, …) that is simply rebroadcast to the other
 *   clients, and
 * * a comment-mark request, which is not rebroadcast but applied to the shared
 *   document — the body belongs to this server, so it is the only place a mark
 *   can be written without the next save dropping it. Every client then gets
 *   the mark through the normal document sync, and the requester gets a result.
 */
export const onStateless = async ({ payload, document, connection }: onStatelessPayload) => {
  // A read-only connection may not announce page events nor write marks.
  if (connection.readOnly) return;

  const markRequest = parsePageCommentMarkRequest(payload);
  if (markRequest) {
    const outcome = applyCommentMarkToDocument(document, markRequest);
    const result: TPageCommentMarkResult = {
      type: PAGE_COMMENT_MARK_RESULT_EVENT,
      thread_id: markRequest.thread_id,
      applied: outcome.applied,
      reason: outcome.reason,
    };
    connection.sendStateless(JSON.stringify(result));
    return;
  }

  const response = DocumentCollaborativeEvents[payload as TDocumentEventsServer]?.client;
  if (response) {
    document.broadcastStateless(response);
  }
};
