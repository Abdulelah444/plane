/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
import Link from "next/link";
import { useTranslation } from "@plane/i18n";
import { ArchiveOutline, ChatOutline, RestoreOutline } from "@makeplane/propel/icons";
import { Avatar } from "@makeplane/propel/components/avatar";
import { IconButton } from "@makeplane/propel/components/icon-button";
import { setToast } from "@plane/blocks/toast";
import { EmptyStateCompact } from "@plane/blocks/empty-state";
// plane types
import type { THomeWidgetProps, TNotification } from "@plane/types";
// plane utils
import { calculateTimeAgo, generateWorkItemLink, getFileURL } from "@plane/utils";
// components
import { CountChip } from "@/components/common/count-chip";
import { NotificationContent } from "@/components/workspace-notifications/sidebar/notification-card/content";
// hooks
import { useNotificationsInbox } from "@/hooks/use-notifications-inbox";
import { useWorkspace } from "@/hooks/store/use-workspace";
// local imports
import { EWidgetKeys, WidgetLoader } from "../loaders";

/**
 * Builds the target link for a work-item notification. The notifications inbox
 * only lists issue notifications (the API filters `entity_name="issue"`), so the
 * link always resolves through the work-item link generator.
 */
function resolveLink(notification: TNotification, workspaceSlug: string): string | null {
  const issue = notification.data?.issue;
  if (!notification.project || !issue?.id) return null;
  return generateWorkItemLink({
    workspaceSlug,
    projectId: notification.project,
    issueId: issue.id,
    projectIdentifier: issue.identifier,
    sequenceId: issue.sequence_id,
  });
}

export const NotificationsWidget = observer(function NotificationsWidget(props: THomeWidgetProps) {
  const { workspaceSlug } = props;
  const slug = workspaceSlug.toString();
  // hooks
  const { t } = useTranslation();
  const { getWorkspaceBySlug } = useWorkspace();
  const { notifications, unreadCount, isLoading, markAsRead, markAsUnread, archive } = useNotificationsInbox(slug);

  // derived values
  const workspaceId = getWorkspaceBySlug(slug)?.id ?? "";
  const linkableNotifications = notifications.filter((notification) => resolveLink(notification, slug));

  return (
    <div>
      <div className="mb-3 flex items-center justify-between gap-2">
        <div className="text-body-sm-semibold text-tertiary">{t("home.notifications.title")}</div>
        {unreadCount > 0 && <CountChip count={unreadCount} />}
      </div>

      {isLoading ? (
        <WidgetLoader widgetKey={EWidgetKeys.NOTIFICATIONS} />
      ) : linkableNotifications.length === 0 ? (
        <div className="flex w-full items-center justify-center rounded-lg border border-subtle-1 bg-surface-1 py-10">
          <EmptyStateCompact assetKey="widget" assetClassName="size-20" title={t("home.notifications.empty")} />
        </div>
      ) : (
        <div className="flex max-h-[360px] flex-col overflow-y-auto">
          {linkableNotifications.map((notification) => (
            <NotificationRow
              key={notification.id}
              notification={notification}
              workspaceSlug={slug}
              workspaceId={workspaceId}
              onMarkAsRead={markAsRead}
              onMarkAsUnread={markAsUnread}
              onArchive={archive}
            />
          ))}
        </div>
      )}
    </div>
  );
});

type TNotificationRowProps = {
  notification: TNotification;
  workspaceSlug: string;
  workspaceId: string;
  onMarkAsRead: (notificationId: string) => Promise<void>;
  onMarkAsUnread: (notificationId: string) => Promise<void>;
  onArchive: (notificationId: string) => Promise<void>;
};

const NotificationRow = observer(function NotificationRow(props: TNotificationRowProps) {
  const { notification, workspaceSlug, workspaceId, onMarkAsRead, onMarkAsUnread, onArchive } = props;
  const { t } = useTranslation();

  const href = resolveLink(notification, workspaceSlug) ?? "#";
  const isUnread = !notification.read_at;
  const triggeredBy = notification.triggered_by_details;
  const issue = notification.data?.issue;
  const projectId = notification.project as string;

  const handleMarkAsRead = async () => {
    try {
      await (isUnread ? onMarkAsRead : onMarkAsUnread)(notification.id);
      setToast({
        title: isUnread ? t("notification.toasts.read") : t("notification.toasts.unread"),
        type: "success",
      });
    } catch (error) {
      console.error(error);
    }
  };

  const handleArchive = async () => {
    try {
      await onArchive(notification.id);
      setToast({ title: t("notification.toasts.archived"), type: "success" });
    } catch (error) {
      console.error(error);
    }
  };

  return (
    <div className="group relative flex items-center gap-2 rounded-md px-2 py-2 hover:bg-layer-1">
      {isUnread && (
        <div className="absolute top-1/2 left-0.5 h-1.5 w-1.5 -translate-y-1/2 rounded-full bg-accent-primary" />
      )}

      <Link href={href} className="flex min-w-0 flex-1 items-center gap-2">
        {triggeredBy ? (
          <Avatar
            alt={triggeredBy.display_name || triggeredBy.first_name}
            fallback={(triggeredBy.display_name || triggeredBy.first_name)?.[0]?.toUpperCase()}
            src={getFileURL(triggeredBy.avatar_url ?? "")}
            size="sm"
          />
        ) : (
          <div className="grid size-6 flex-shrink-0 place-items-center rounded-full bg-layer-1" />
        )}

        <div className="min-w-0 flex-1">
          <div
            className={`line-clamp-1 truncate ${isUnread ? "text-body-xs-semibold text-primary" : "text-body-xs-regular text-secondary"}`}
          >
            <NotificationContent
              notification={notification}
              workspaceId={workspaceId}
              workspaceSlug={workspaceSlug}
              projectId={projectId}
              isUnread={isUnread}
            />
          </div>
          <div className="flex items-center gap-1.5 text-caption-sm-regular text-tertiary">
            {issue?.identifier && issue?.sequence_id && (
              <span className="whitespace-nowrap">
                {issue.identifier}-{issue.sequence_id}
              </span>
            )}
            {issue?.name && <span className="truncate">{issue.name}</span>}
            <span className="flex-shrink-0">
              · {notification.created_at && calculateTimeAgo(notification.created_at)}
            </span>
          </div>
        </div>
      </Link>

      <div className="flex flex-shrink-0 items-center gap-1 opacity-0 transition-opacity group-focus-within:opacity-100 group-hover:opacity-100">
        <IconButton
          variant="ghost"
          size="xs"
          aria-label={isUnread ? t("notification.options.mark_read") : t("notification.options.mark_unread")}
          icon={
            isUnread ? (
              <ChatOutline className="size-4 text-icon-secondary" />
            ) : (
              <RestoreOutline className="size-4 text-icon-secondary" />
            )
          }
          onClick={(e) => {
            e.preventDefault();
            e.stopPropagation();
            handleMarkAsRead();
          }}
        />
        <IconButton
          variant="ghost"
          size="xs"
          aria-label={t("notification.options.mark_archive")}
          icon={<ArchiveOutline className="size-4 text-icon-secondary" />}
          onClick={(e) => {
            e.preventDefault();
            e.stopPropagation();
            handleArchive();
          }}
        />
      </div>
    </div>
  );
});
