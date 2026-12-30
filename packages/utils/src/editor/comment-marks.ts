/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

export const COMMENT_MARK_ATTRIBUTE = "data-comment-thread-id";

const MARK_TAG_RE = /<mark\b[^>]*>|<\/mark\s*>/gi;
const SPOT_TAG_RE = /<comment-spot\b[^>]*>|<\/comment-spot\s*>/gi;
const COMMENT_MARK_ATTR_RE = /\bdata-comment-thread-id\b/i;

/**
 * Remove anchored comment mark wrappers and zero-width `comment-spot` nodes
 * from HTML while keeping the marked text and any other markup untouched.
 * Marks may be nested/overlapping; a stack keeps plain `<mark>` tags (without a
 * thread id) intact. A `comment-spot` carries no text, so it is dropped whole.
 */
export const stripCommentMarks = (html: string): string => {
  if (!html || !/<mark\b|comment-spot\b/i.test(html)) return html;

  let result = "";
  let lastIndex = 0;
  const stack: boolean[] = [];
  let match: RegExpExecArray | null;
  MARK_TAG_RE.lastIndex = 0;

  while ((match = MARK_TAG_RE.exec(html)) !== null) {
    const tag = match[0];
    const isClosing = tag.startsWith("</");
    result += html.slice(lastIndex, match.index);

    if (!isClosing) {
      const isCommentMark = COMMENT_MARK_ATTR_RE.test(tag);
      stack.push(isCommentMark);
      if (!isCommentMark) result += tag;
    } else {
      const isCommentMark = stack.pop();
      if (isCommentMark === false) result += tag;
    }

    lastIndex = match.index + tag.length;
  }

  result += html.slice(lastIndex);
  // A spot is zero-width and carries no text: drop the whole element.
  return result.replace(SPOT_TAG_RE, "");
};
