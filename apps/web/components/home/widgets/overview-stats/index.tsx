/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
import useSWR from "swr";
import { useTranslation } from "@plane/i18n";
// plane types
import { AssigneeOutline, CheckDoneOutline, ClockOutline, CreatedAtOutline } from "@makeplane/propel/icons";
import type { THomeWidgetProps, TOverviewStatsWidgetResponse } from "@plane/types";
// plane web services
import { WorkspaceService } from "@/services/workspace.service";
import { OverviewStatsEmptyState } from "../empty-states";
import { EWidgetKeys, WidgetLoader } from "../loaders";

const WIDGET_KEY = EWidgetKeys.OVERVIEW_STATS;
const workspaceService = new WorkspaceService();

const EMPTY_STATS: TOverviewStatsWidgetResponse = {
  assigned_issues_count: 0,
  completed_issues_count: 0,
  created_issues_count: 0,
  pending_issues_count: 0,
};

type TStatTileProps = {
  count: number;
  label: string;
  icon: React.ReactNode;
};

const StatTile = ({ count, label, icon }: TStatTileProps) => (
  <div className="flex flex-col gap-1.5 rounded-lg border border-subtle-1 bg-surface-1 p-3">
    <div className="flex items-center gap-1.5 text-body-sm-regular text-secondary">
      <span className="grid size-4 place-items-center text-tertiary">{icon}</span>
      <span className="truncate">{label}</span>
    </div>
    <div className="text-h3-semibold text-primary tabular-nums">{count}</div>
  </div>
);

export const OverviewStatsWidget = observer(function OverviewStatsWidget(props: THomeWidgetProps) {
  const { workspaceSlug } = props;
  const { t } = useTranslation();

  const { data: stats, isLoading } = useSWR(
    workspaceSlug ? `WORKSPACE_OVERVIEW_STATS_${workspaceSlug}` : null,
    workspaceSlug ? () => workspaceService.fetchWorkspaceOverviewStats(workspaceSlug.toString()) : null,
    {
      revalidateIfStale: false,
      revalidateOnFocus: false,
      revalidateOnReconnect: false,
    }
  );

  const { assigned_issues_count, completed_issues_count, created_issues_count, pending_issues_count } =
    stats ?? EMPTY_STATS;

  const tiles: Array<TStatTileProps & { key: string }> = [
    {
      key: "assigned",
      count: assigned_issues_count,
      label: t("home.overview_stats.assigned"),
      icon: <AssigneeOutline className="size-4" />,
    },
    {
      key: "completed",
      count: completed_issues_count,
      label: t("home.overview_stats.completed"),
      icon: <CheckDoneOutline className="size-4" />,
    },
    {
      key: "created",
      count: created_issues_count,
      label: t("home.overview_stats.created"),
      icon: <CreatedAtOutline className="size-4" />,
    },
    {
      key: "pending",
      count: pending_issues_count,
      label: t("home.overview_stats.pending"),
      icon: <ClockOutline className="size-4" />,
    },
  ];

  const isEmpty = !isLoading && tiles.every((tile) => tile.count === 0);

  return (
    <div>
      <div className="mb-3 flex items-center justify-between">
        <div className="text-body-sm-semibold text-tertiary">{t("home.overview_stats.title")}</div>
      </div>

      {isLoading ? (
        <WidgetLoader widgetKey={WIDGET_KEY} />
      ) : isEmpty ? (
        <OverviewStatsEmptyState />
      ) : (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          {tiles.map((tile) => (
            <StatTile key={tile.key} count={tile.count} label={tile.label} icon={tile.icon} />
          ))}
        </div>
      )}
    </div>
  );
});
