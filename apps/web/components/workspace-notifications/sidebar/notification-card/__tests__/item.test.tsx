/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { TNotification } from "@plane/types";

vi.mock("@plane/i18n", async () => {
  const notification = await import("../../../../../../../packages/i18n/src/locales/en/notification.json");
  const lookup = (key: string): string => {
    let node: unknown = notification.default;
    for (const part of key.split(".")) {
      node = node && typeof node === "object" ? (node as Record<string, unknown>)[part] : undefined;
    }
    return typeof node === "string" ? node : key;
  };
  return { useTranslation: () => ({ t: (key: string) => lookup(key) }) };
});

vi.mock("@makeplane/propel/components/avatar", () => ({
  Avatar: ({ alt }: { alt?: string }) => <span data-testid="avatar" aria-label={alt} />,
}));
vi.mock("@makeplane/propel/components/icon-button", () => ({
  IconButton: () => <button type="button" data-testid="icon-button" />,
}));
vi.mock("@makeplane/propel/components/tooltip", () => ({
  Tooltip: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));
vi.mock("@makeplane/propel/components/menu", () => ({
  Menu: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  MenuContent: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  MenuItem: () => null,
  MenuTrigger: () => null,
}));
vi.mock("@plane/blocks/layout", () => ({
  Row: ({ children, onClick, className }: { children: React.ReactNode; onClick?: () => void; className?: string }) => (
    // The real Row is a clickable row; this stub keeps the same behavior.
    // oxlint-disable-next-line jsx-a11y/click-events-have-key-events
    <div role="row" onClick={onClick} className={className}>
      {children}
    </div>
  ),
}));
vi.mock("@plane/blocks/toast", () => ({ setToast: vi.fn() }));
vi.mock("@makeplane/propel/components/dialog", () => ({
  Dialog: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  DialogActions: () => null,
  DialogBody: () => null,
  DialogClose: () => null,
  DialogCloseGroup: () => null,
  DialogContent: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  DialogHeader: () => null,
  DialogHeading: () => null,
  DialogMain: () => null,
  DialogTitle: () => null,
}));
vi.mock("@makeplane/propel/components/icon", () => ({ Icon: () => null }));
vi.mock("@makeplane/propel/components/tabs", () => ({
  Tab: () => null,
  Tabs: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  TabsList: () => null,
}));
vi.mock("@plane/blocks/property-select", () => ({ DateSelect: () => null }));
vi.mock("@plane/blocks/select", () => ({ Select: () => null }));
vi.mock("@makeplane/propel/icons", async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>();
  return {
    ...actual,
    ClockOutline: (props: Record<string, unknown>) => <span data-testid="clock-icon" {...props} />,
    PagesOutline: (props: Record<string, unknown>) => <span data-testid="page-icon" {...props} />,
  };
});
vi.mock("@/hooks/use-platform-os", () => ({ usePlatformOS: () => ({ isMobile: false }) }));
vi.mock("@/hooks/store/user", () => ({ useUserProfile: () => ({ data: {} }) }));

const router = vi.hoisted(() => ({ push: vi.fn() }));
vi.mock("@/hooks/use-app-router", () => ({ useAppRouter: () => router }));

const issueDetail = vi.hoisted(() => ({
  getIsIssuePeeked: vi.fn(() => false),
  setPeekIssue: vi.fn(),
}));
vi.mock("@/hooks/store/use-issue-detail", () => ({ useIssueDetail: () => issueDetail }));

const workspaceState = vi.hoisted(() => ({
  getWorkspaceBySlug: () => ({ id: "ws-1" }),
}));
vi.mock("@/hooks/store/use-workspace", () => ({ useWorkspace: () => workspaceState }));

const storeState = vi.hoisted(() => ({
  notification: undefined as TNotification | undefined,
  markAsRead: vi.fn(),
}));
vi.mock("@/hooks/store/notifications", () => ({
  useWorkspaceNotifications: () => ({
    currentSelectedNotificationId: undefined,
    setCurrentSelectedNotificationId: vi.fn(),
  }),
}));
vi.mock("@/hooks/store/notifications/use-notification", () => ({
  useNotification: () => ({
    asJson: storeState.notification,
    markNotificationAsRead: storeState.markAsRead,
  }),
}));

import { NotificationItem } from "../item";

const actor = {
  id: "u1",
  first_name: "Ada",
  display_name: "Ada Lovelace",
  avatar_url: "",
  is_bot: false,
} as any;

const pageNotification = (kind: string, overrides: Partial<TNotification> = {}): TNotification =>
  ({
    id: "n1",
    entity_name: "page",
    entity_identifier: "page-1",
    project: "p1",
    workspace: "ws-1",
    sender: kind === "page_comment" ? "in_app:page_activities:commented" : "in_app:page_activities:mentioned",
    message: "Hi",
    title: "Hi",
    data: {
      id: "page-1",
      page_id: "page-1",
      name: "Launch Plan",
      project_id: "p1",
      module_id: null,
      type: kind,
      snippet: "the snippet text",
      thread_id: "thread-1",
      comment_id: "c1",
      issue: undefined,
      issue_activity: {
        id: undefined,
        actor: undefined,
        field: undefined,
        issue_comment: undefined,
        verb: "created",
        new_value: undefined,
        old_value: undefined,
      },
    },
    triggered_by_details: actor,
    read_at: null,
    archived_at: null,
    snoozed_till: null,
    is_inbox_issue: false,
    is_mentioned_notification: kind !== "page_comment",
    created_at: "2026-12-29T10:00:00Z",
    updated_at: "2026-12-29T10:00:00Z",
    created_by: "u1",
    updated_by: "u1",
    ...overrides,
  }) as unknown as TNotification;

const renderItem = (notification: TNotification) => {
  storeState.notification = notification;
  return render(<NotificationItem workspaceSlug="acme" notificationId={notification.id} />);
};

describe("NotificationItem — page notifications", () => {
  beforeEach(() => {
    router.push.mockReset();
    storeState.markAsRead.mockReset();
    storeState.markAsRead.mockResolvedValue(undefined);
    issueDetail.setPeekIssue.mockReset();
  });

  it("shows the page name and action for a page body mention", () => {
    renderItem(pageNotification("page_mention"));
    expect(screen.getByText(/Ada Lovelace/)).toBeTruthy();
    expect(screen.getByText(/mentioned you in/)).toBeTruthy();
    expect(screen.getAllByText("Launch Plan").length).toBeGreaterThan(0);
    expect(screen.getByText(/the snippet text/)).toBeTruthy();
    expect(screen.getByTestId("page-icon")).toBeTruthy();
  });

  it("shows the action for a comment mention", () => {
    renderItem(pageNotification("page_comment_mention"));
    expect(screen.getByText(/mentioned you in a comment on/)).toBeTruthy();
    expect(screen.getAllByText("Launch Plan").length).toBeGreaterThan(0);
  });

  it("shows the action for a thread reply", () => {
    renderItem(pageNotification("page_comment"));
    expect(screen.getByText(/replied in a thread on/)).toBeTruthy();
    expect(screen.getAllByText("Launch Plan").length).toBeGreaterThan(0);
  });

  it("opens the page route with the thread param and marks the notification read", async () => {
    const user = userEvent.setup();
    renderItem(pageNotification("page_comment_mention"));
    await user.click(screen.getByRole("row"));
    expect(router.push).toHaveBeenCalledWith("/acme/projects/p1/pages/page-1?thread=thread-1");
    expect(storeState.markAsRead).toHaveBeenCalledWith("acme");
    expect(issueDetail.setPeekIssue).toHaveBeenCalledWith(undefined);
  });

  it("opens the module Page tab when the page is linked to a module", async () => {
    const user = userEvent.setup();
    const notification = pageNotification("page_mention");
    notification.data = { ...notification.data!, module_id: "m1" } as any;
    renderItem(notification);
    await user.click(screen.getByRole("row"));
    expect(router.push).toHaveBeenCalledWith("/acme/projects/p1/modules/m1?tab=page&thread=thread-1");
  });

  it("does not re-mark an already read notification", async () => {
    const user = userEvent.setup();
    renderItem(pageNotification("page_mention", { read_at: "2026-12-29T11:00:00Z" }));
    await user.click(screen.getByRole("row"));
    expect(storeState.markAsRead).not.toHaveBeenCalled();
  });

  it("keeps issue notifications unchanged: peeks the issue and opens no page link", async () => {
    const user = userEvent.setup();
    renderItem(
      pageNotification("page_mention", {
        entity_name: "issue",
        entity_identifier: "i1",
        data: {
          issue: {
            id: "i1",
            identifier: "PROJ",
            sequence_id: 12,
            name: "Fix bug",
            state_name: "Todo",
            state_group: "unstarted",
          },
          issue_activity: {
            id: "a1",
            actor: "u1",
            field: "comment",
            issue_comment: "c1",
            verb: "created",
            new_value: "hello",
            old_value: undefined,
          },
        } as any,
      })
    );
    expect(screen.getByText(/PROJ/)).toBeTruthy();
    await user.click(screen.getByRole("row"));
    expect(router.push).not.toHaveBeenCalled();
    expect(issueDetail.setPeekIssue).toHaveBeenCalledWith({ workspaceSlug: "acme", projectId: "p1", issueId: "i1" });
  });
});
