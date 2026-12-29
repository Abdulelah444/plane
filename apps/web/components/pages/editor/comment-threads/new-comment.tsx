/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
// plane imports
import { useTranslation } from "@plane/i18n";
// local imports
import { useOptionalPageCommentThreads } from "./provider";

/**
 * The one always-available entry to start a comment: inserts a spot at the
 * caret and opens its thread. Selecting text and picking "Comment" still
 * anchors a range; both funnel into the provider's `submitComment`.
 */
export const PageNewCommentButton = observer(function PageNewCommentButton() {
  const { t } = useTranslation();
  const threads = useOptionalPageCommentThreads();
  if (!threads) return null;
  return (
    <button
      type="button"
      onClick={() => threads.startCommentAtCaret()}
      className="inline-flex items-center gap-1 rounded-sm px-2 py-1 text-body-xs-medium text-tertiary hover:bg-surface-2 hover:text-primary"
      data-testid="page-new-comment"
    >
      {t("page_comments.new_comment")}
    </button>
  );
});
