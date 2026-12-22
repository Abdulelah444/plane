/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
import { useParams, usePathname } from "next/navigation";
// plane imports
import { EmptyStateCompact } from "@plane/blocks/empty-state";
import { useTranslation } from "@plane/i18n";
import type { THomeWidgetKeys, THomeWidgetProps } from "@plane/types";
// hooks
import { useHome } from "@/hooks/store/use-home";
import { useProject } from "@/hooks/store/use-project";
import { useCopilotContext } from "@/hooks/store/use-copilot-context";
// local imports
import { StickiesWidget } from "../stickies/widget";
import { AISummaryWidget } from "./widgets/ai-summary";
import { AgentSuggestionsWidget } from "./widgets/agent-suggestions";
import { HomeLoader, NoProjectsEmptyState, OverviewStatsWidget, RecentActivityWidget } from "./widgets";
import { DashboardQuickLinks } from "./widgets/links";
import { ManageWidgetsModal } from "./widgets/manage";
import { MyIssuesWidget } from "./widgets/my-issues";
import { IssuesByPriorityWidget, IssuesByStateGroupsWidget } from "./widgets/issues-distribution";
import { NewInProjectWidget } from "./widgets/new-in-project";
import { NotificationsWidget } from "./widgets/notifications";
import { PinnedItemsWidget } from "./widgets/pinned-items";
import { ResumeWidget } from "./widgets/resume";

const AssignedIssuesWidget = (props: THomeWidgetProps) => <MyIssuesWidget {...props} filter="assigned" />;
const CreatedIssuesWidget = (props: THomeWidgetProps) => <MyIssuesWidget {...props} filter="created" />;

export const HOME_WIDGETS_LIST: {
  [key in THomeWidgetKeys]: {
    component: React.FC<THomeWidgetProps> | null;
    fullWidth: boolean;
    title: string;
  };
} = {
  quick_links: {
    component: DashboardQuickLinks,
    fullWidth: false,
    title: "home.quick_links.title_plural",
  },
  recents: {
    component: RecentActivityWidget,
    fullWidth: false,
    title: "home.recents.title",
  },
  resume: {
    component: ResumeWidget,
    fullWidth: false,
    title: "home.resume.title",
  },
  my_stickies: {
    component: StickiesWidget,
    fullWidth: false,
    title: "stickies.title",
  },
  overview_stats: {
    component: OverviewStatsWidget,
    fullWidth: false,
    title: "home.overview_stats.title",
  },
  assigned_issues: {
    component: AssignedIssuesWidget,
    fullWidth: false,
    title: "home.my_issues.assigned_title",
  },
  created_issues: {
    component: CreatedIssuesWidget,
    fullWidth: false,
    title: "home.my_issues.created_title",
  },
  issues_by_state_groups: {
    component: IssuesByStateGroupsWidget,
    fullWidth: false,
    title: "home.issues_by_state_groups.title",
  },
  issues_by_priority: {
    component: IssuesByPriorityWidget,
    fullWidth: false,
    title: "home.issues_by_priority.title",
  },
  ai_summary: {
    component: AISummaryWidget,
    fullWidth: false,
    title: "home.ai_summary.title",
  },
  new_in_project: {
    component: NewInProjectWidget,
    fullWidth: false,
    title: "home.new_in_project.title",
  },
  new_at_plane: {
    component: null,
    fullWidth: false,
    title: "home.new_at_plane.title",
  },
  quick_tutorial: {
    component: null,
    fullWidth: false,
    title: "home.quick_tutorial.title",
  },
  pinned_items: {
    component: PinnedItemsWidget,
    fullWidth: false,
    title: "home.pinned.title",
  },
  notifications: {
    component: NotificationsWidget,
    fullWidth: false,
    title: "home.notifications.title",
  },
  agent_suggestions: {
    component: AgentSuggestionsWidget,
    fullWidth: false,
    title: "copilot.home.title",
  },
};

export const DashboardWidgets = observer(function DashboardWidgets() {
  // router
  const { workspaceSlug } = useParams();
  // navigation
  const pathname = usePathname();
  // store hooks
  const { toggleWidgetSettings, widgetsMap, showWidgetSettings, orderedWidgets, isAnyWidgetEnabled, loading } =
    useHome();
  const { loader } = useProject();
  // plane hooks
  const { t } = useTranslation();
  // derived values
  const isWikiApp = pathname.includes(`/${workspaceSlug.toString()}/pages`);
  const enabledWidgets = orderedWidgets.filter((key) => widgetsMap[key]?.is_enabled);
  // register the workspace home widgets as a copilot list layer.
  useCopilotContext({
    type: "list",
    id: "home",
    title: "Workspace home",
    kind: "home",
    label: "your workspace home widgets",
    layout: "dashboard",
    count: enabledWidgets.length,
    shown: enabledWidgets.length,
    items: enabledWidgets.map((key) => ({ id: key, name: key })),
  });
  if (!workspaceSlug) return null;
  if (loading || loader !== "loaded") return <HomeLoader />;

  return (
    <div className="relative flex h-full w-full flex-col gap-7">
      <ManageWidgetsModal
        workspaceSlug={workspaceSlug.toString()}
        isModalOpen={showWidgetSettings}
        handleOnClose={() => toggleWidgetSettings(false)}
      />
      {!isWikiApp && <NoProjectsEmptyState />}

      {isAnyWidgetEnabled ? (
        <div className="flex flex-col gap-12 pt-3 pb-4">
          {orderedWidgets.map((key) => {
            const WidgetComponent = HOME_WIDGETS_LIST[key]?.component;
            const isEnabled = widgetsMap[key]?.is_enabled;
            if (!WidgetComponent || !isEnabled) return null;
            return <WidgetComponent key={key} workspaceSlug={workspaceSlug.toString()} />;
          })}
        </div>
      ) : (
        <div className="grid h-full w-full place-items-center">
          <EmptyStateCompact
            title={t("home.empty.widgets.title")}
            description={t("home.empty.widgets.description")}
            assetKey="widget"
          />
        </div>
      )}
    </div>
  );
});
