/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

// types
import type { IUserLite } from "../users";

export type TPageExtended = object;

/**
 * The anchor of a page comment, in the same shape a work item comment uses so
 * one component renders both. `thread_id` matches a
 * `<mark data-comment-thread-id>` wrapper in the page body.
 */
export type TPageCommentAnchor = {
  thread_id: string;
  /** `range` quotes text; `spot` is a zero-width marker at the caret. */
  kind?: "range" | "spot";
  quoted_text: string;
  prefix: string;
  suffix: string;
  resolved_at: string | null;
  resolved_by: string | null;
};

/** A comment on a page. */
export type TPageComment = {
  id: string;
  page: string;
  actor: string;
  actor_detail?: IUserLite;
  comment_html: string;
  comment_stripped: string | null;
  /** The quoted ranges this comment is anchored to (several highlights, one comment). */
  anchors: TPageCommentAnchor[];
  /** The thread this comment belongs to; set for general (unanchored) discussion too. */
  thread_id?: string | null;
  resolved_at: string | null;
  resolved_by: string | null;
  /** Set when the body was edited after posting; null while the comment is new. */
  edited_at?: string | null;
  /** A tombstone: the thread's first comment was deleted while replies remain. */
  is_deleted?: boolean;
  created_at: string;
  updated_at: string;
};

/** What a page comment targets: a page body or a work item description. */
export type TCommentTargetKind = "page" | "issue";

/** A range (or a caret `spot`) the server should anchor in the stored page body. */
export type TPageCommentMark = {
  thread_id: string;
  kind?: "range" | "spot";
  quoted_text?: string;
  prefix?: string;
  suffix?: string;
};

/** What the page mark endpoint answers: which ranges it placed, which it could not find. */
export type TPageCommentMarksResponse = {
  id: string;
  description_html: string;
  placed: string[];
  unplaced: string[];
};
