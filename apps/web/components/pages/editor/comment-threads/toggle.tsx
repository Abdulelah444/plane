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
 * Opens (or closes) the page's comment panel and shows how many open threads
 * the page has. Rendered in the page editor toolbar, inside the comment
 * provider, so it disappears on pages that mount no comment provider.
 */
export const PageCommentsToggle = observer(function PageCommentsToggle() {
  const { t } = useTranslation();
  const threads = useOptionalPageCommentThreads();
  if (!threads) return null;
  const openCount = threads.getOpenThreadCount();
  const unreadCount = threads.unreadThreadIds.length;
  const label = t("page_comments.panel.name");
  return (
    <>
      <button
        type="button"
        onClick={() => (threads.isPanelOpen ? threads.closeThread() : threads.openThreads())}
        aria-label={openCount > 0 ? `${label} (${openCount})` : label}
        aria-expanded={threads.isPanelOpen}
        aria-pressed={threads.isPanelOpen}
        className={`inline-flex items-center gap-1 rounded-sm px-2 py-1 text-body-xs-medium hover:bg-surface-2 ${
          threads.isPanelOpen ? "bg-surface-2 text-primary" : "text-tertiary hover:text-primary"
        }`}
        data-testid="page-comments-toggle"
      >
        <span>{label}</span>
        {openCount > 0 && (
          <span className="text-tertiary" data-testid="page-comments-toggle-count">
            ({openCount})
          </span>
        )}
        {unreadCount > 0 && (
          <span
            className="grid size-4 place-items-center rounded-full bg-accent-primary text-[10px] font-semibold text-white"
            data-testid="page-comments-unread-badge"
            aria-label={t("page_comments.thread.unread")}
          >
            {unreadCount}
          </span>
        )}
      </button>
      <button
        type="button"
        onClick={() => threads.setGutterVisible(!threads.isGutterVisible)}
        aria-label={t("page_comments.gutter.toggle")}
        aria-pressed={threads.isGutterVisible}
        className="inline-flex items-center gap-1 rounded-sm px-2 py-1 text-body-xs-medium text-tertiary hover:bg-surface-2 hover:text-primary"
        data-testid="page-comments-gutter-toggle"
      >
        <span>{t("page_comments.gutter.toggle")}</span>
      </button>
    </>
  );
});
