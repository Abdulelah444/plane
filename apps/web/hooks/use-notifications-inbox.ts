/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useCallback } from "react";
import useSWR from "swr";
// plane types
import type { TNotification } from "@plane/types";
// services
import workspaceNotificationService from "@/services/workspace-notification.service";

const NOTIFICATIONS_LIMIT = 10;

export type TNotificationsInbox = {
  notifications: TNotification[];
  unreadCount: number;
};

const inboxKey = (workspaceSlug: string) => `WORKSPACE_NOTIFICATIONS_INBOX_${workspaceSlug}`;

const extractResults = (
  response: Awaited<ReturnType<typeof workspaceNotificationService.fetchNotifications>>
): TNotification[] => {
  if (!response) return [];
  if (Array.isArray(response)) return response;
  return response.results ?? [];
};

const fetchInbox = async (workspaceSlug: string): Promise<TNotificationsInbox> => {
  const params = {
    snoozed: false,
    archived: false,
    per_page: NOTIFICATIONS_LIMIT,
    cursor: `${NOTIFICATIONS_LIMIT}:0:0`,
  };
  const [response, unreadCount] = await Promise.all([
    workspaceNotificationService.fetchNotifications(workspaceSlug, params),
    workspaceNotificationService.fetchUnreadNotificationsCount(workspaceSlug),
  ]);

  return {
    notifications: extractResults(response),
    unreadCount: unreadCount?.total_unread_notifications_count ?? 0,
  };
};

/**
 * Per-workspace notification inbox for the home "Notifications" widget.
 * Reads the latest unarchived notifications and the unread count together so a
 * single SWR key drives both, and exposes mark-read / archive actions that
 * revalidate on completion.
 */
export function useNotificationsInbox(workspaceSlug?: string) {
  const slug = workspaceSlug?.toString();
  const { data, isLoading, isValidating, mutate } = useSWR<TNotificationsInbox>(
    slug ? inboxKey(slug) : null,
    slug ? () => fetchInbox(slug) : null,
    {
      revalidateIfStale: false,
      revalidateOnFocus: false,
      revalidateOnReconnect: false,
    }
  );

  const notifications = data?.notifications ?? [];
  const unreadCount = data?.unreadCount ?? 0;

  const markAsRead = useCallback(
    async (notificationId: string) => {
      if (!slug) return;
      await workspaceNotificationService.markNotificationAsRead(slug, notificationId);
      await mutate();
    },
    [slug, mutate]
  );

  const markAsUnread = useCallback(
    async (notificationId: string) => {
      if (!slug) return;
      await workspaceNotificationService.markNotificationAsUnread(slug, notificationId);
      await mutate();
    },
    [slug, mutate]
  );

  const archive = useCallback(
    async (notificationId: string) => {
      if (!slug) return;
      await workspaceNotificationService.markNotificationAsArchived(slug, notificationId);
      await mutate();
    },
    [slug, mutate]
  );

  return {
    notifications,
    unreadCount,
    isLoading,
    isValidating,
    markAsRead,
    markAsUnread,
    archive,
    mutate,
  };
}
