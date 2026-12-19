/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
import useSWR from "swr";
import { useTranslation } from "@plane/i18n";
import { STATE_GROUPS } from "@plane/constants";
import type { THomeWidgetProps, TIssuePriorities, TIssuesDistributionWidgetResponse, TStateGroups } from "@plane/types";
import { EmptyStateCompact } from "@plane/blocks/empty-state";
// services
import { WorkspaceService } from "@/services/workspace.service";
// local imports
import { DistributionDonutChart, type TDistributionDatum } from "./donut-chart";
import { EWidgetKeys, WidgetLoader } from "../loaders";

const WIDGET_KEY = EWidgetKeys.ISSUES_DISTRIBUTION;
const workspaceService = new WorkspaceService();

const STATE_GROUP_ORDER: TStateGroups[] = ["backlog", "unstarted", "started", "completed", "cancelled"];
const PRIORITY_ORDER: TIssuePriorities[] = ["urgent", "high", "medium", "low", "none"];

const PRIORITY_COLORS: Record<TIssuePriorities, string> = {
  urgent: "#991b1b",
  high: "#ef4444",
  medium: "#f59e0b",
  low: "#16a34a",
  none: "#e5e5e5",
};

type TDistributionCardProps = {
  title: string;
  emptyStateTitle: string;
  emptyStateAsset: "state" | "priority";
  data: TDistributionDatum[];
  isLoading: boolean;
};

const DistributionCard = ({ title, emptyStateTitle, emptyStateAsset, data, isLoading }: TDistributionCardProps) => {
  const isEmpty = !isLoading && data.every((datum) => datum.count === 0);

  return (
    <div>
      <div className="mb-3 flex items-center justify-between">
        <div className="text-body-sm-semibold text-tertiary">{title}</div>
      </div>

      {isLoading ? (
        <WidgetLoader widgetKey={WIDGET_KEY} />
      ) : isEmpty ? (
        <div className="flex w-full items-center justify-center rounded-lg border border-subtle-1 bg-surface-1 py-6">
          <EmptyStateCompact assetKey={emptyStateAsset} assetClassName="size-20" title={emptyStateTitle} />
        </div>
      ) : (
        <DistributionDonutChart data={data} />
      )}
    </div>
  );
};

export const IssuesByStateGroupsWidget = observer(function IssuesByStateGroupsWidget(props: THomeWidgetProps) {
  const { workspaceSlug } = props;
  const { t } = useTranslation();

  const { data, isLoading } = useSWR<TIssuesDistributionWidgetResponse>(
    workspaceSlug ? `WORKSPACE_ISSUES_DISTRIBUTION_${workspaceSlug}` : null,
    workspaceSlug ? () => workspaceService.fetchWorkspaceIssuesDistribution(workspaceSlug.toString()) : null,
    {
      revalidateIfStale: false,
      revalidateOnFocus: false,
      revalidateOnReconnect: false,
    }
  );

  const countByGroup = new Map(data?.state_groups.map((row) => [row.state, row.count]) ?? []);
  const chartData: TDistributionDatum[] = STATE_GROUP_ORDER.map((group) => ({
    key: group,
    label: t(`workspace_projects.state.${group}`),
    count: countByGroup.get(group) ?? 0,
    color: STATE_GROUPS[group].color,
  }));

  return (
    <DistributionCard
      title={t("home.issues_by_state_groups.title")}
      emptyStateTitle={t("home.issues_by_state_groups.empty_state")}
      emptyStateAsset="state"
      data={chartData}
      isLoading={isLoading}
    />
  );
});

export const IssuesByPriorityWidget = observer(function IssuesByPriorityWidget(props: THomeWidgetProps) {
  const { workspaceSlug } = props;
  const { t } = useTranslation();

  const { data, isLoading } = useSWR<TIssuesDistributionWidgetResponse>(
    workspaceSlug ? `WORKSPACE_ISSUES_DISTRIBUTION_${workspaceSlug}` : null,
    workspaceSlug ? () => workspaceService.fetchWorkspaceIssuesDistribution(workspaceSlug.toString()) : null,
    {
      revalidateIfStale: false,
      revalidateOnFocus: false,
      revalidateOnReconnect: false,
    }
  );

  const countByPriority = new Map(data?.priorities.map((row) => [row.priority, row.count]) ?? []);
  const chartData: TDistributionDatum[] = PRIORITY_ORDER.map((priority) => ({
    key: priority,
    label: t(priority === "none" ? "common.none" : `issue.priority.${priority}`),
    count: countByPriority.get(priority) ?? 0,
    color: PRIORITY_COLORS[priority],
  }));

  return (
    <DistributionCard
      title={t("home.issues_by_priority.title")}
      emptyStateTitle={t("home.issues_by_priority.empty_state")}
      emptyStateAsset="priority"
      data={chartData}
      isLoading={isLoading}
    />
  );
});
