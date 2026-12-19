/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

// components
import { MyIssuesWidgetLoader } from "./my-issues";
import { OverviewStatsWidgetLoader } from "./overview-stats";
import { QuickLinksWidgetLoader } from "./quick-links";
import { RecentActivityWidgetLoader } from "./recent-activity";

// types

type Props = {
  widgetKey: EWidgetKeys;
};

export enum EWidgetKeys {
  RECENT_ACTIVITY = "recent_activity",
  QUICK_LINKS = "quick_links",
  OVERVIEW_STATS = "overview_stats",
  MY_ISSUES = "my_issues",
}

export function WidgetLoader(props: Props) {
  const { widgetKey } = props;

  const loaders = {
    [EWidgetKeys.RECENT_ACTIVITY]: <RecentActivityWidgetLoader />,
    [EWidgetKeys.QUICK_LINKS]: <QuickLinksWidgetLoader />,
    [EWidgetKeys.OVERVIEW_STATS]: <OverviewStatsWidgetLoader />,
    [EWidgetKeys.MY_ISSUES]: <MyIssuesWidgetLoader />,
  };

  return loaders[widgetKey];
}
