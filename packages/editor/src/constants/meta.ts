/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

export enum CORE_EDITOR_META {
  SKIP_FILE_DELETION = "skipFileDeletion",
  INTENTIONAL_DELETION = "intentionalDeletion",
  ADD_TO_HISTORY = "addToHistory",
  /**
   * The transaction only moves comment marks around, so the doc-change callback
   * (`onChange`) must not fire: the mark is persisted by the comment path, not
   * the debounced body save.
   */
  SKIP_ON_CHANGE = "skipOnChange",
  /**
   * The transaction only changed which comment threads render as resolved
   * (a DOM class on the anchors), so the comment gutter re-measures.
   */
  COMMENT_RESOLVED = "commentResolved",
}
