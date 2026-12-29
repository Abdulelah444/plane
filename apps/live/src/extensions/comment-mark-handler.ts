/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { Extension, onConfigurePayload } from "@hocuspocus/server";
import { logger } from "@plane/logger";
import { Redis } from "@/extensions/redis";
import { applyCommentMarkToDocument } from "@/lib/comment-marks-in-document";
import { AdminCommand, isPageCommentMarkCommand } from "@/types/admin-commands";
import type { PageCommentMarkCommandData } from "@/types/admin-commands";

/**
 * Applies `page_comment_mark` admin commands from the API to an open document.
 *
 * The API writes a Copilot-created anchored page comment itself, so it has no
 * collaboration socket to send the client's usual `page_comment_mark`
 * stateless message from. It publishes this admin command instead: any live
 * server holding the document open places the mark in the shared Yjs document,
 * so every open editor shows the highlight immediately and the next save keeps
 * it.
 */
export class CommentMarkHandler implements Extension {
  name = "CommentMarkHandler";
  priority = 998;

  async onConfigure({ instance }: onConfigurePayload) {
    const redisExt = instance.configuration.extensions.find((ext) => ext instanceof Redis);
    if (!redisExt) {
      logger.warn("[COMMENT_MARK_HANDLER] Redis extension not found");
      return;
    }

    redisExt.onAdminCommand<PageCommentMarkCommandData>(AdminCommand.PAGE_COMMENT_MARK, async (data) => {
      if (!isPageCommentMarkCommand(data)) return;
      const document = instance.documents.get(data.docId);
      if (!document) return; // Not loaded here: the API's HTML/binary write covers the next load.

      try {
        const outcome = applyCommentMarkToDocument(document, {
          thread_id: data.thread_id,
          quoted_text: data.quoted_text,
          prefix: data.prefix ?? "",
          suffix: data.suffix ?? "",
          ...(data.kind === "spot" ? ({ kind: "spot" } as const) : {}),
        });
        logger.info(
          `[COMMENT_MARK_HANDLER] Applied mark ${data.thread_id} to ${data.docId}: ${String(outcome.applied)}`
        );
      } catch (error) {
        logger.error(`[COMMENT_MARK_HANDLER] Failed to apply mark to ${data.docId}:`, error);
      }
    });
  }
}
