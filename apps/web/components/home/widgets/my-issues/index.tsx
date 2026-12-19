/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import { observer } from "mobx-react";
import useSWR from "swr";
import { useTranslation } from "@plane/i18n";
// plane types
import type { THomeWidgetProps, TIssuesListTypes, TIssue } from "@plane/types";
// plane web services
import { WorkspaceService } from "@/services/workspace.service";
// plane utils
import { renderFormattedPayloadDate } from "@plane/utils";
// hooks
import { useUser } from "@/hooks/store/user";
// components
import { MyIssuesEmptyState } from "../empty-states/my-issues";
import { EWidgetKeys, WidgetLoader } from "../loaders";
import { MyIssuesRow } from "./issue-row";

const WIDGET_KEY = EWidgetKeys.MY_ISSUES;
const workspaceService = new WorkspaceService();

export type TMyIssuesWidgetProps = THomeWidgetProps & {
  // "assigned" filters by assignees, "created" filters by created_by
  filter: "assigned" | "created";
};

const TABS: { key: TIssuesListTypes; i18n_key: string }[] = [
  { key: "pending", i18n_key: "home.my_issues.tabs.pending" },
  { key: "upcoming", i18n_key: "home.my_issues.tabs.upcoming" },
  { key: "overdue", i18n_key: "home.my_issues.tabs.overdue" },
  { key: "completed", i18n_key: "home.my_issues.tabs.completed" },
];

export const MyIssuesWidget = observer(function MyIssuesWidget(props: TMyIssuesWidgetProps) {
  const { workspaceSlug, filter } = props;
  // states
  const [tab, setTab] = useState<TIssuesListTypes>("pending");
  const { t } = useTranslation();
  // hooks
  const { data: currentUser } = useUser();
  const currentUserId = currentUser?.id;

  const { data, isLoading } = useSWR(
    workspaceSlug && currentUserId ? `WORKSPACE_MY_ISSUES_${filter}_${workspaceSlug}_${tab}` : null,
    workspaceSlug && currentUserId
      ? () => {
          const today = renderFormattedPayloadDate(new Date());
          return workspaceService.getViewIssues(workspaceSlug.toString(), {
            [filter === "assigned" ? "assignees" : "created_by"]: currentUserId,
            ...(tab === "pending"
              ? { state_group: "backlog,unstarted,started" }
              : tab === "upcoming"
                ? { target_date: `${today};after` }
                : tab === "overdue"
                  ? { target_date: `${today};before` }
                  : { state_group: "completed" }),
            per_page: 20,
          });
        }
      : null,
    {
      revalidateIfStale: false,
      revalidateOnFocus: false,
      revalidateOnReconnect: false,
    }
  );

  const issues: TIssue[] = Array.isArray(data?.results) ? (data.results as TIssue[]) : [];

  return (
    <div>
      <div className="mb-3 flex items-center justify-between">
        <div className="text-body-sm-semibold text-tertiary">
          {t(filter === "assigned" ? "home.my_issues.assigned_title" : "home.my_issues.created_title")}
        </div>
      </div>

      <div className="mb-3 flex items-center gap-1">
        {TABS.map(({ key, i18n_key }) => (
          <button
            key={key}
            type="button"
            onClick={() => setTab(key)}
            className={`rounded-md px-2.5 py-1 text-body-xs-medium transition-colors ${
              tab === key ? "bg-layer-1 text-primary" : "text-tertiary hover:text-secondary"
            }`}
          >
            {t(i18n_key)}
          </button>
        ))}
      </div>

      {isLoading ? (
        <WidgetLoader widgetKey={WIDGET_KEY} />
      ) : issues.length === 0 ? (
        <MyIssuesEmptyState />
      ) : (
        <div className="vertical-scrollbar scrollbar-sm flex max-h-[228px] flex-col overflow-y-auto">
          {issues.map((issue) => (
            <MyIssuesRow key={issue.id} issue={issue} workspaceSlug={workspaceSlug.toString()} />
          ))}
        </div>
      )}
    </div>
  );
});
