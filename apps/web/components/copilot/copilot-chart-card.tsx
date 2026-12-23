/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useTranslation } from "@plane/i18n";
import { AreaChart } from "@plane/blocks/charts/area-chart";
import { BarChart } from "@plane/blocks/charts/bar-chart";
import { LineChart } from "@plane/blocks/charts/line-chart";
import { PieChart } from "@plane/blocks/charts/pie-chart";
import type { ReactNode } from "react";
import type { TCopilotChart } from "@plane/types";

/**
 * A chart drawn with the app's own chart components: the chat's answer, a
 * chart the model showed in a conversation, and the editor's data block.
 *
 * One component for all three, so a chart looks identical wherever it appears:
 * the chart in the conversation and the one in the document it was placed in
 * are the same drawing, not two. A surface that cannot import the chart library
 * (the editor package) uses the registry at the end of this file.
 */

export const CHART_COLORS = ["#3f76ff", "#f59e0b", "#16a34a", "#dc2626", "#8b5cf6", "#0891b2", "#d9d9d9"];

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

/** How a surface draws a chart: the app's card, given the spec. */
export type TCopilotChartRenderer = (props: { chart: TCopilotChart }) => ReactNode;

let chartRenderer: TCopilotChartRenderer | null = null;

/**
 * Register the app's chart renderer, so a surface that cannot import the chart
 * library (the editor package) still draws with it. Idempotent, and reset to
 * `null` by a test that does not want one.
 */
export const setCopilotChartRenderer = (renderer: TCopilotChartRenderer | null): void => {
  chartRenderer = renderer;
};

/** The registered renderer, or `null` when the app has not supplied one yet. */
export const getCopilotChartRenderer = (): TCopilotChartRenderer | null => chartRenderer;

/** The app's card, registered for every surface that draws a chart. */
setCopilotChartRenderer(({ chart }) => <CopilotChartCard chart={chart} />);
