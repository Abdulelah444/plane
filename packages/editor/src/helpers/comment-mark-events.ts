/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * Writing comment marks into a collaborative document.
 *
 * The page editor's body is a Yjs document. Everything else (the HTML mirror in
 * the database) is a copy the live server keeps, so a mark written into the
 * mirror disappears on the next save. The authoritative document is therefore
 * the only place a mark can live, and this is the message that asks the live
 * server to put one there:
 *
 *   client  →  stateless "page_comment_mark"  { thread_id, quoted_text, prefix, suffix }
 *   server  →  applies it to the shared document and broadcasts
 *              stateless "page_comment_mark_result" { thread_id, applied, ... }
 *
 * Yjs merges the change with whatever anyone typed at the same time, which is
 * what lets two people anchor while they edit.
 */

/**
 * A range or spot a page comment is anchored to; sent by a client that just
 * posted a comment. `kind: "spot"` carries no quote: it places a
 * `comment-spot` node at the gap between `prefix` and `suffix`.
 */
export type TPageCommentMarkRequest = {
  thread_id: string;
  quoted_text?: string;
  prefix?: string;
  suffix?: string;
  kind?: "range" | "spot";
};

export const PAGE_COMMENT_MARK_EVENT = "page_comment_mark";
export const PAGE_COMMENT_MARK_RESULT_EVENT = "page_comment_mark_result";

/** What the live server answers after applying a mark request. */
export type TPageCommentMarkResult = {
  type: typeof PAGE_COMMENT_MARK_RESULT_EVENT;
  thread_id: string;
  applied: boolean;
  /** Why it was not applied: the quote is gone, or the request was malformed. */
  reason?: "not_found" | "invalid";
};

/** The stateless payload a client sends to ask for a mark. */
export function pageCommentMarkPayload(request: TPageCommentMarkRequest): string {
  return JSON.stringify({ type: PAGE_COMMENT_MARK_EVENT, ...request });
}

/**
 * Ask the live server to place a mark in the page body.
 *
 * `emit` is the editor's realtime sender (`emitRealTimeUpdate`). Returns false
 * when the editor has no open collaboration connection, in which case the
 * caller should say the highlight could not be placed rather than pretend.
 */
export function requestPageCommentMark(
  emit: ((payload: string) => void) | undefined,
  request: TPageCommentMarkRequest
): boolean {
  if (!emit) return false;
  emit(pageCommentMarkPayload(request));
  return true;
}

/**
 * Wait briefly for a requested mark to reach the document.
 *
 * The mark arrives through the collaboration connection, so it is visible a
 * moment after the request, not immediately. Resolves true as soon as
 * `isPlaced()` says so, and false after `timeout` — the caller then knows the
 * highlight did not land (the quote may be gone), without guessing.
 */
export function waitForPageCommentMark(isPlaced: () => boolean, timeout = 4000, interval = 100): Promise<boolean> {
  if (isPlaced()) return Promise.resolve(true);
  // Each poll answers once: "placed", or "give up". The first answer wins
  // because the timer is cleared before the promise is resolved.
  const poll = (remaining: number): Promise<boolean> =>
    new Promise<boolean>((resolve) => {
      setTimeout(() => {
        if (isPlaced() || remaining <= 0) {
          resolve(isPlaced());
          return;
        }
        void poll(remaining - interval).then(resolve);
      }, interval);
    });
  return poll(timeout - interval);
}

/** Read a mark request out of a stateless payload, or null when it is one. */
export function parsePageCommentMarkRequest(payload: string): TPageCommentMarkRequest | null {
  try {
    const parsed: unknown = JSON.parse(payload);
    if (typeof parsed !== "object" || parsed === null) return null;
    const message = parsed as Record<string, unknown>;
    if (message.type !== PAGE_COMMENT_MARK_EVENT) return null;
    const threadId = message.thread_id;
    const quotedText = message.quoted_text;
    const kind = message.kind === "spot" ? "spot" : "range";
    // A spot has no quote; only a range requires one.
    if (typeof threadId !== "string") return null;
    if (kind === "range" && typeof quotedText !== "string") return null;
    const prefix = typeof message.prefix === "string" ? message.prefix : "";
    const suffix = typeof message.suffix === "string" ? message.suffix : "";
    if (kind === "spot" && !prefix.trim() && !suffix.trim()) return null;
    const request: TPageCommentMarkRequest = {
      thread_id: threadId,
      quoted_text: typeof quotedText === "string" ? quotedText : "",
      prefix,
      suffix,
    };
    if (kind === "spot") request.kind = "spot";
    return request;
  } catch {
    return null;
  }
}
