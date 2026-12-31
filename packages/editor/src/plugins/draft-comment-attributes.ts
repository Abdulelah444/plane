/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * Shared constants for local draft anchors (kept in their own module so the
 * draft plugin, the gutter and the styles can reference them without a cycle).
 */

/** Attribute on a draft spot's widget element: a draft, never the real `data-comment-thread-id`. */
export const DRAFT_SPOT_ATTRIBUTE = "data-draft-spot-id";

/** Class on a draft's rendered span/glyph; the styles mirror the real anchor. */
export const DRAFT_COMMENT_CLASS = "comment-thread-draft";
