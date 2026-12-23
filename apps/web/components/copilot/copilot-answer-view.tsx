/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
import { useState } from "react";
import { Link } from "react-router";
// plane imports
import { useTranslation } from "@plane/i18n";
import { STATE_GROUPS } from "@plane/constants";
import { AreaChart } from "@plane/blocks/charts/area-chart";
import { BarChart } from "@plane/blocks/charts/bar-chart";
import { LineChart } from "@plane/blocks/charts/line-chart";
import { PieChart } from "@plane/blocks/charts/pie-chart";
import { setChartRenderer } from "@plane/editor";
import { Popover, PopoverContent, PopoverTrigger } from "@makeplane/propel/components/popover";
import { cn } from "@plane/utils";
import type { TAICopilotToolResult } from "@plane/types";
// hooks
import { useIssues } from "@/hooks/store/use-issues";
import { useMember } from "@/hooks/store/use-member";
import { useProject } from "@/hooks/store/use-project";
import { useProjectState } from "@/hooks/store/use-project-state";
import { useRouterParams } from "@/hooks/store/use-router-params";
// components
import {
  type TCopilotAnswerSource,
  type TCopilotAnswerWorkItem,
  type TCopilotChart,
  type TCopilotKeyValue,
  answerCharts,
  answerSources,
  answerWorkItems,
  resultKeyValues,
} from "./copilot-answer";
import { chipHref, readResultEntities, resolveProjectId } from "./copilot-result-utils";

/**
 * The app-native rendering of an answer's tool results: work-item cards with
 * the live state, assignees and priority from the MobX stores; charts drawn with
 * the app's own chart components; and the always-visible Sources list.
 *
 * Every surface here honours the copilot's per-person / per-workspace switches
 * (``richResults``, ``sources``); when a surface is off the answer stays plain
 * text and its components do not render.
 */

/** A stable palette for pie slices and series, drawn from the app's state colours. */
const CHART_COLORS = ["#3f76ff", "#f59e0b", "#16a34a", "#dc2626", "#8b5cf6", "#0891b2", "#d9d9d9"];

const STATE_GROUP_COLOR: Record<string, string> = Object.fromEntries(
  Object.values(STATE_GROUPS).map((group) => [group.key, group.color])
);

const PRIORITY_LABEL: Record<string, string> = {
  urgent: "Urgent",
  high: "High",
  medium: "Medium",
  low: "Low",
  none: "None",
};

/** A work-item card: clickable, with live state, assignee and priority. */
export const CopilotWorkItemCard = observer(function CopilotWorkItemCard(props: {
  workspaceSlug: string;
  item: TCopilotAnswerWorkItem;
  /** Whether the inline quick action (change state) is offered. */
  editable: boolean;
  /** Change the work item's state; resolves once the change is saved. */
  onChangeState: (item: TCopilotAnswerWorkItem, stateId: string) => Promise<void>;
}) {
  const { workspaceSlug, item, editable, onChangeState } = props;
  const { t } = useTranslation();
  const projectStore = useProject();
  const stateStore = useProjectState();
  const memberStore = useMember();
  const { projectId: routeProjectId } = useRouterParams();
  // The issue store map carries every work item the app has loaded; when this
  // item is there, its live state wins over the tool result's snapshot.
  const { issueMap } = useIssues();
  const live = issueMap[item.id];
  const [saving, setSaving] = useState(false);

  const projectId =
    live?.project_id ??
    item.projectId ??
    resolveProjectId(undefined, routeProjectId, projectStore.getProjectById, projectStore.getProjectByIdentifier);
  const href = projectId
    ? chipHref(workspaceSlug, projectId, { kind: "issue", id: item.id, label: item.identifier })
    : undefined;
  const stateId = live?.state_id ?? item.stateId;
  const state = stateStore.getStateById(stateId);
  const stateName = state?.name ?? item.stateName ?? "";
  const stateColor = state?.color ?? item.stateColor ?? STATE_GROUP_COLOR[item.stateGroup ?? ""] ?? "#d9d9d9";
  const priority = live?.priority ?? item.priority;
  const assigneeIds = live?.assignee_ids ?? item.assigneeIds;
  // Live member names first; the tool result's own names fill in for members the
  // store has not loaded (a result from another project, for example).
  const storeNames = assigneeIds
    .map((id) => memberStore.getUserDetails(id)?.display_name)
    .filter((name): name is string => Boolean(name));
  const assigneeNames = (storeNames.length > 0 ? storeNames : item.assigneeNames).slice(0, 3);
  const projectStates = projectId ? (stateStore.getProjectStates(projectId) ?? []) : [];

  const chooseState = async (nextStateId: string) => {
    if (nextStateId === stateId) return;
    setSaving(true);
    try {
      await onChangeState(item, nextStateId);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div
      className="flex flex-col gap-1.5 rounded-md border border-subtle bg-layer-1 p-2"
      data-testid="copilot-work-item-card"
      data-work-item-id={item.id}
    >
      {href ? (
        <Link
          to={href}
          className="min-w-0 truncate text-body-sm-medium text-primary hover:underline"
          data-testid="copilot-work-item-link"
        >
          {item.identifier ? <span className="text-tertiary">{item.identifier} </span> : null}
          {item.name}
        </Link>
      ) : (
        <span className="min-w-0 truncate text-body-sm-medium text-primary">{item.name}</span>
      )}
      <div className="flex flex-wrap items-center gap-1.5">
        {/* State: a dot plus the name; clickable to change it in place. */}
        {editable && projectStates.length > 0 ? (
          <Popover>
            <PopoverTrigger
              render={
                <button
                  type="button"
                  disabled={saving}
                  aria-label={t("copilot.answer.change_state", { name: item.identifier || item.name })}
                  className="inline-flex items-center gap-1.5 rounded-full border border-subtle px-2 py-0.5 text-caption-sm-regular text-secondary hover:bg-layer-2 disabled:opacity-50"
                  data-testid="copilot-work-item-state"
                />
              }
            >
              <span aria-hidden className="size-2 rounded-full" style={{ backgroundColor: stateColor }} />
              {stateName || t("copilot.answer.change_state_short")}
            </PopoverTrigger>
            <PopoverContent variant="rich" side="bottom" align="start" sideOffset={4}>
              <ul className="flex w-48 flex-col">
                {projectStates.map((option) => (
                  <li key={option.id}>
                    <button
                      type="button"
                      onClick={() => void chooseState(option.id)}
                      className={cn(
                        "flex w-full items-center gap-1.5 rounded-sm px-2 py-1 text-left text-caption-sm-regular hover:bg-layer-2",
                        option.id === stateId ? "text-accent-primary" : "text-secondary"
                      )}
                      data-testid="copilot-work-item-state-option"
                    >
                      <span aria-hidden className="size-2 rounded-full" style={{ backgroundColor: option.color }} />
                      {option.name}
                    </button>
                  </li>
                ))}
              </ul>
            </PopoverContent>
          </Popover>
        ) : (
          stateName && (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-subtle px-2 py-0.5 text-caption-sm-regular text-secondary">
              <span aria-hidden className="size-2 rounded-full" style={{ backgroundColor: stateColor }} />
              {stateName}
            </span>
          )
        )}
        {priority && (
          <span
            className="rounded-full border border-subtle px-2 py-0.5 text-caption-sm-regular text-secondary"
            data-testid="copilot-work-item-priority"
          >
            {PRIORITY_LABEL[priority] ?? priority}
          </span>
        )}
        <span
          className="rounded-full border border-subtle px-2 py-0.5 text-caption-sm-regular text-tertiary"
          data-testid="copilot-work-item-assignees"
        >
          {assigneeNames.length > 0 ? assigneeNames.join(", ") : t("copilot.answer.unassigned")}
        </span>
      </div>
    </div>
  );
});

/** A chart drawn from an aggregate tool result with the app's chart components. */
export function CopilotChartCard(props: { chart: TCopilotChart }) {
  const { chart } = props;
  const { t } = useTranslation();

  const renderChart = () => {
    if (chart.kind === "pie") {
      return (
        <PieChart
          className="size-full"
          dataKey="value"
          data={chart.points.map((point) => ({ key: point.key, name: point.name, value: point.value }))}
          cells={chart.points.map((point, index) => ({
            key: point.key,
            fill: CHART_COLORS[index % CHART_COLORS.length],
          }))}
          showTooltip
          tooltipLabel={chart.metricLabel}
          paddingAngle={2}
          cornerRadius={4}
          innerRadius="50%"
          showLabel={false}
        />
      );
    }
    if (chart.kind === "line") {
      const comparison = chart.comparison?.points;
      const data = chart.points.map((point, index) => ({
        key: point.key,
        name: point.name,
        value: point.value,
        ...(comparison ? { comparison: comparison[index]?.value ?? 0 } : {}),
      }));
      return (
        <LineChart
          className="size-full"
          data={data}
          lines={[
            {
              key: "value",
              label: chart.metricLabel,
              stroke: CHART_COLORS[0],
              fill: CHART_COLORS[0],
              dashedLine: false,
              showDot: true,
              smoothCurves: false,
            },
            ...(chart.comparison
              ? [
                  {
                    key: "comparison",
                    label: chart.comparison.label,
                    stroke: CHART_COLORS[2],
                    fill: CHART_COLORS[2],
                    dashedLine: false,
                    showDot: true,
                    smoothCurves: false,
                  },
                ]
              : []),
          ]}
          xAxis={{ key: "name" }}
          yAxis={{ key: "value" }}
          showTooltip
        />
      );
    }
    if (chart.kind === "burndown") {
      // Remaining work as a filled area with the ideal straight line over it.
      return (
        <AreaChart
          className="size-full"
          data={chart.points.map((point) => ({
            key: point.key,
            name: point.name,
            value: point.value,
            ideal: point.ideal ?? 0,
          }))}
          areas={[
            {
              key: "value",
              label: chart.metricLabel,
              stackId: "one",
              fill: CHART_COLORS[0],
              strokeColor: CHART_COLORS[0],
              fillOpacity: 0.25,
              strokeOpacity: 1,
              showDot: false,
              smoothCurves: false,
            },
          ]}
          comparisonLine={{ dashedLine: true, strokeColor: "#9ca3af" }}
          xAxis={{ key: "name" }}
          yAxis={{ key: "value" }}
          showTooltip
        />
      );
    }
    return (
      <BarChart
        className="size-full"
        data={chart.points.map((point) => ({ key: point.key, name: point.name, value: point.value }))}
        bars={[
          {
            key: "value",
            label: chart.metricLabel,
            stackId: "one",
            fill: CHART_COLORS[0],
            textClassName: "",
            showTopBorderRadius: () => true,
            showBottomBorderRadius: () => true,
          },
        ]}
        xAxis={{ key: "name" }}
        yAxis={{ key: "value" }}
        barSize={20}
        showTooltip
      />
    );
  };

  return (
    <figure
      className="flex w-full flex-col gap-1 rounded-md border border-subtle bg-layer-1 p-2"
      data-testid="copilot-chart"
      data-chart-kind={chart.kind}
    >
      <figcaption className="flex items-center justify-between gap-2">
        <span className="truncate text-caption-sm-medium text-secondary">{chart.title}</span>
        {chart.summary && (
          <span className="shrink-0 text-caption-sm-regular text-tertiary" data-testid="copilot-chart-summary">
            {t("copilot.answer.burndown_summary", {
              total: chart.summary.total,
              completed: chart.summary.completed,
              remaining: chart.summary.remaining,
            })}
          </span>
        )}
      </figcaption>
      <div className="h-[220px] w-full">{renderChart()}</div>
      {/* The numbers stay readable when the chart cannot paint (and to screen readers). */}
      <table className="sr-only">
        <caption>{chart.title}</caption>
        <tbody>
          {chart.points.map((point) => (
            <tr key={point.key}>
              <th scope="row">{point.name}</th>
              <td>{point.value}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </figure>
  );
}

/**
 * The editor's chart data block draws with the app's chart components, not its
 * own copy of a charting library. Registering the same card the chat uses means
 * a chart in a document and the chart it came from look identical.
 */
setChartRenderer(({ chart }) => <CopilotChartCard chart={chart} />);

/** One source row: a deep link when the entity has a route, a label otherwise. */
function SourceRow(props: { source: TCopilotAnswerSource }) {
  const { source } = props;
  if (!source.href) return <span className="truncate text-caption-sm-regular text-secondary">{source.label}</span>;
  return (
    <Link
      to={source.href}
      className="truncate text-caption-sm-regular text-accent-primary hover:underline"
      data-testid="copilot-source-link"
    >
      {source.label}
    </Link>
  );
}

/** The Sources list under an answer: every entity it used, always visible. */
export function CopilotAnswerSources(props: { sources: TCopilotAnswerSource[] }) {
  const { sources } = props;
  const { t } = useTranslation();
  if (sources.length === 0) return null;
  return (
    <section className="mt-2 flex flex-col gap-1 border-t border-subtle pt-1.5" data-testid="copilot-sources">
      <h4 className="text-caption-sm-medium text-tertiary">{t("copilot.answer.sources")}</h4>
      <ul className="flex flex-wrap gap-1">
        {sources.map((source) => (
          <li
            key={`${source.kind}-${source.id}`}
            className="max-w-full rounded-full border border-subtle bg-layer-1 px-2 py-0.5"
          >
            <SourceRow source={source} />
          </li>
        ))}
      </ul>
    </section>
  );
}

/** A readable key/value view of a result shape nothing else recognises. */
export function CopilotKeyValueView(props: { rows: TCopilotKeyValue[] }) {
  if (props.rows.length === 0) return null;
  return (
    <dl className="mt-1 grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5" data-testid="copilot-key-value">
      {props.rows.map((row) => (
        <div key={row.key} className="contents">
          <dt className="text-caption-sm-regular text-tertiary">{row.key}</dt>
          <dd className="truncate text-caption-sm-regular text-secondary" title={row.value}>
            {row.value}
          </dd>
        </div>
      ))}
    </dl>
  );
}

/** Work-item cards, charts and Sources for one answer's tool results. */
export const CopilotAnswer = observer(function CopilotAnswer(props: {
  workspaceSlug: string;
  results: TAICopilotToolResult[];
  surfaces: { richResults: boolean; sources: boolean };
  onChangeWorkItemState: (item: TCopilotAnswerWorkItem, stateId: string) => Promise<void>;
}) {
  const { workspaceSlug, results, surfaces, onChangeWorkItemState } = props;
  const projectStore = useProject();
  const { projectId: routeProjectId } = useRouterParams();
  const resolve = (ref?: string) =>
    resolveProjectId(ref, routeProjectId, projectStore.getProjectById, projectStore.getProjectByIdentifier);
  const items = surfaces.richResults ? answerWorkItems(results) : [];
  const charts = surfaces.richResults ? answerCharts(results) : [];
  const sources = surfaces.sources ? answerSources(workspaceSlug, results, resolve) : [];

  if (items.length === 0 && charts.length === 0 && sources.length === 0) return null;

  return (
    <div className="mt-2 flex flex-col gap-2" data-testid="copilot-answer">
      {items.length > 0 && (
        <div className="flex flex-col gap-1.5" data-testid="copilot-work-items">
          {items.map((item) => (
            <CopilotWorkItemCard
              key={item.id}
              workspaceSlug={workspaceSlug}
              item={item}
              editable
              onChangeState={onChangeWorkItemState}
            />
          ))}
        </div>
      )}
      {charts.map((chart) => (
        <CopilotChartCard key={`${chart.kind}-${chart.title}`} chart={chart} />
      ))}
      <CopilotAnswerSources sources={sources} />
    </div>
  );
});

/** Entity chips for a read-tool result, with unknown shapes as key/values. */
export const CopilotReadResultSummary = observer(function CopilotReadResultSummary(props: {
  workspaceSlug: string;
  tool: string;
  result: Record<string, unknown>;
  arguments: Record<string, unknown>;
}) {
  const { workspaceSlug, tool, result, arguments: args } = props;
  const projectStore = useProject();
  const { projectId: routeProjectId } = useRouterParams();
  const entities = readResultEntities(tool, result);
  if (entities.length === 0) {
    // Any shape the chips do not know is readable field by field, never raw JSON.
    return <CopilotKeyValueView rows={resultKeyValues(result)} />;
  }
  const projectId = resolveProjectId(
    typeof args?.project_id === "string" ? args.project_id : undefined,
    routeProjectId,
    projectStore.getProjectById,
    projectStore.getProjectByIdentifier
  );
  return (
    <span className="ml-1 inline-flex flex-wrap items-center gap-1">
      {entities.map((entity) => {
        const href = chipHref(workspaceSlug, projectId, entity);
        if (!href) return <span key={`${entity.kind}-${entity.id}`}>{entity.label}</span>;
        return (
          <Link
            key={`${entity.kind}-${entity.id}`}
            to={href}
            className="rounded-full border border-subtle bg-layer-2 px-2 py-0.5 text-caption-sm-regular text-accent-primary hover:bg-layer-1"
          >
            {entity.label}
          </Link>
        );
      })}
    </span>
  );
});
