/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { TNotification, TNotificationPageData } from "@plane/types";

export type TPageNotification = {
  pageId: string;
  pageName: string;
  moduleId: string | null;
  threadId: string | null;
  kind: string;
  snippet: string;
};

/** The page notification payload, or null for any other entity (work items etc.). */
export function getPageNotification(notification: TNotification | undefined): TPageNotification | null {
  if (!notification || notification.entity_name !== "page") return null;
  const data = notification.data as (TNotificationPageData & { page?: TNotificationPageData }) | undefined;
  if (!data) return null;
  const pageId = data.page_id ?? data.id ?? notification.entity_identifier;
  if (!pageId) return null;
  const type = data.type ?? data.page?.type ?? "";
  return {
    pageId,
    pageName: data.name ?? data.page?.name ?? "",
    moduleId: data.module_id ?? data.page?.module_id ?? null,
    threadId: data.thread_id ?? null,
    kind: type,
    snippet: data.snippet ?? "",
  };
}

/**
 * Where a page notification should take the reader: the module Page tab when
 * the page belongs to a module, otherwise the page route. `?thread=` opens the
 * comment panel on the notification's thread.
 */
export function getPageNotificationLink(
  page: TPageNotification,
  workspaceSlug: string,
  projectId: string
): string | null {
  if (!workspaceSlug || !projectId || !page.pageId) return null;
  const base = page.moduleId
    ? `/${workspaceSlug}/projects/${projectId}/modules/${page.moduleId}`
    : `/${workspaceSlug}/projects/${projectId}/pages/${page.pageId}`;
  const params = new URLSearchParams();
  if (page.moduleId) params.set("tab", "page");
  if (page.threadId) params.set("thread", page.threadId);
  const query = params.toString();
  return query ? `${base}?${query}` : base;
}

/** The i18n key for the action line of a page notification kind. */
export function getPageNotificationActionKey(kind: string): string {
  switch (kind) {
    case "page_comment_mention":
      return "notification.page.mentioned_in_comment";
    case "page_comment":
      return "notification.page.replied_in_thread";
    case "page_comment_resolved":
      return "notification.page.resolved_thread";
    default:
      return "notification.page.mentioned_in_page";
  }
}
