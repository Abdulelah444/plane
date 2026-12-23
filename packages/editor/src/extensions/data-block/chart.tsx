/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { ReactNode } from "react";
import { useState } from "react";
import { NodeViewWrapper } from "@tiptap/react";
import type { NodeViewProps } from "@tiptap/react";
// plane imports
import { Button } from "@makeplane/propel/components/button";
import type { TCopilotChart } from "@plane/types";
// local imports
import type { TDataBlockCommentHandlers } from "./extension";
import type { TChartBlockData } from "./types";

/**
 * How the host draws a chart.
 *
 * `packages/editor` does not depend on `recharts`: it is a heavy charting
 * library the editor has no other use for, and the app already draws this exact
 * spec (`TCopilotChart`) with its own components. So the editor accepts a
 * renderer from the host instead of bundling a second copy — and when no
 * renderer is supplied (a read-only server render, a test), the block degrades
 * to the same readable table its stored HTML carries.
 */
export type TChartRenderer = (props: { chart: TCopilotChart }) => ReactNode;

/** The host's chart renderer, set once by the app that owns the chart library. */
let hostChartRenderer: TChartRenderer | null = null;

/** Called by the app at mount to supply its chart component; returns a reset for tests. */
export const setChartRenderer = (renderer: TChartRenderer | null): void => {
  hostChartRenderer = renderer;
};

export const getChartRenderer = (): TChartRenderer | null => hostChartRenderer;

type Props = {
  data: TChartBlockData;
  editable: boolean;
  onDelete: () => void;
  /** The block's stable id, set on the wrapper so a thread can be attributed. */
  blockId?: string;
  /** Open comment threads inside this block, for the count badge. */
  threadCount?: number;
  onOpenThreads?: () => void;
};

/** The chart's own title, then its caption; either may be missing. */
const chartHeading = (data: TChartBlockData): string =>
  [data.spec?.title, data.caption].filter((part): part is string => Boolean(part && part.trim())).join(" — ");

/**
 * The fallback table: every point (and the burndown line, when there is one) as
 * rows. This is what renders when the host has no chart component, so a chart is
 * never invisible — and it is the same reading the stored HTML gives a reader.
 */
const ChartTable = (props: { chart: TCopilotChart }) => {
  const { chart } = props;
  const points = chart.points ?? [];
  if (points.length === 0) return <p className="p-3 text-caption-sm-regular text-tertiary">This chart has no data.</p>;
  const comparison = chart.comparison?.points;
  // A point's id is its key; two points may share one (or have none), so the
  // position disambiguates. The list is annotated once, keyed by a data-dependent
  // id, rather than keying rows by a bare index.
  const rows = points.map((point, index) => ({
    point,
    id: `${index}-${point.key || point.name || "point"}`,
    other: comparison?.[index]?.value,
  }));
  return (
    <div className="overflow-x-auto p-3">
      <table className="w-full text-caption-sm-regular">
        <thead>
          <tr className="text-left text-tertiary">
            <th className="py-1 pr-3">{chart.kind === "pie" ? "Slice" : "Point"}</th>
            <th className="py-1 pr-3">{chart.metricLabel || "Value"}</th>
            {chart.kind === "burndown" && <th className="py-1 pr-3">Ideal</th>}
            {comparison && <th className="py-1">{chart.comparison?.label}</th>}
          </tr>
        </thead>
        <tbody>
          {rows.map(({ point, id, other }) => (
            <tr key={id} className="text-primary">
              <td className="py-1 pr-3">{point.name}</td>
              <td className="py-1 pr-3">{point.value}</td>
              {chart.kind === "burndown" && <td className="py-1 pr-3">{point.ideal ?? ""}</td>}
              {comparison && <td className="py-1">{other ?? ""}</td>}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
};

/**
 * Chart block: the copilot's chart spec drawn with the host app's chart
 * components. Bar, line, pie and burndown are all the spec allows.
 */
export const ChartBlock = (props: Props) => {
  const { data, editable, onDelete, blockId, threadCount = 0, onOpenThreads } = props;
  const [confirmDelete, setConfirmDelete] = useState(false);
  const heading = chartHeading(data);
  const Renderer = getChartRenderer();
  const spec = data.spec;

  return (
    <NodeViewWrapper className="data-block data-block-chart my-3" data-block-kind="chart" data-block-id={blockId}>
      <div className="min-w-0 rounded-md border border-subtle">
        <div className="flex flex-wrap items-center gap-2 border-b border-subtle p-2">
          <span className="text-body-sm-medium text-primary">{heading || "Chart"}</span>
          <div className="ml-auto flex items-center gap-1.5">
            {threadCount > 0 && onOpenThreads && (
              <button
                type="button"
                className="rounded-full bg-accent-subtle px-1.5 py-0.5 text-caption-sm-regular text-accent-primary"
                onClick={onOpenThreads}
              >
                {threadCount} {threadCount === 1 ? "comment" : "comments"}
              </button>
            )}
          </div>
        </div>

        {spec ? (
          <div className="h-64 p-2" data-chart-kind={spec.kind}>
            {Renderer ? <Renderer chart={spec} /> : <ChartTable chart={spec} />}
          </div>
        ) : (
          <p className="p-3 text-caption-sm-regular text-tertiary">This chart has no data.</p>
        )}

        <div className="flex items-center justify-end gap-2 p-1.5">
          {confirmDelete ? (
            <>
              <span className="mr-auto text-caption-sm-regular text-danger-primary">Delete this chart?</span>
              <Button
                variant="secondary"
                size="sm"
                stretch="auto"
                label="Cancel"
                onClick={() => setConfirmDelete(false)}
              />
              <Button variant="danger" size="sm" stretch="auto" label="Delete" onClick={onDelete} />
            </>
          ) : (
            editable && (
              <Button
                variant="secondary"
                size="sm"
                stretch="auto"
                label="Delete block"
                onClick={() => setConfirmDelete(true)}
              />
            )
          )}
        </div>
      </div>
    </NodeViewWrapper>
  );
};

/** The tiptap node view for a chart block. Comments wrap every kind through here. */
export const ChartBlockView = (props: NodeViewProps) => {
  const data = (props.node.attrs.data as TChartBlockData | null) ?? {
    kind: "chart",
    spec: { kind: "bar", title: "", metricLabel: "", points: [] },
  };
  const blockId = (props.node.attrs.blockId as string) || "";
  const handlers = (props.extension.storage as { handlers?: TDataBlockCommentHandlers } | undefined)?.handlers;
  const threadCount = handlers?.getThreadCount?.(blockId) ?? 0;
  return (
    <ChartBlock
      data={data}
      editable={props.editor.isEditable}
      onDelete={props.deleteNode}
      blockId={blockId}
      threadCount={threadCount}
      onOpenThreads={handlers?.onOpenThreads ? () => handlers.onOpenThreads?.(blockId) : undefined}
    />
  );
};
