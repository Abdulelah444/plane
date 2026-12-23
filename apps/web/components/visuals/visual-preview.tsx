/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { FC, ReactNode } from "react";
import { MermaidDiagramView } from "@plane/editor";
import type { TCopilotChart } from "@plane/types";
// local imports
import { CopilotChartCard, getCopilotChartRenderer } from "@/components/copilot/copilot-chart-card";
import { VisualFrame } from "@/components/copilot/visual-frame";

/**
 * One preview for every kind of visual, everywhere outside the document editor.
 *
 * A visual is one of three things — a Mermaid diagram, a chart spec, or an HTML
 * document — and each has exactly one way to be drawn:
 *
 * - `mermaid` goes through `MermaidDiagramView` in `@plane/editor`, the very
 *   renderer the editor's Mermaid block uses (plan 3/8). Never a second copy, so
 *   a definition looks the same in the chat and in the document it lands in.
 * - `chart` is the app's own chart card (`CopilotChartCard`), the same one the
 *   editor's chart block draws through its renderer registry.
 * - `html` is an untrusted document, so it only ever runs in the sandboxed frame
 *   (`VisualFrame`): opaque origin, never `allow-same-origin`, and its script
 *   content lives in a frame and never in the app's DOM.
 *
 * Where this is *not* the vault preview: `components/vault/html-preview.tsx`
 * loads the document from its own served URL (so `#fragment` navigation works
 * and the server supplies the storage shim), which an inline document — the
 * chat's, the editor block's — cannot do. Converging the two is still open; the
 * note in `VisualFrame` records exactly what remains different.
 */

export type TVisualKind = "mermaid" | "chart" | "html";

export type TVisualPreviewData = {
  kind: TVisualKind;
  /** One short line saying what it shows; read by people and exports alike. */
  caption?: string;
  /** The Mermaid source, for `kind: "mermaid"`. */
  diagram?: string;
  /** The chart spec, for `kind: "chart"`. */
  chart?: TCopilotChart;
  /** A complete HTML document, for `kind: "html"`. */
  html?: string;
  /** The frame's own starting height, in px, for `kind: "html"`. */
  minHeight?: number;
};

type Props = {
  visual: TVisualPreviewData;
  /** The frame height a Mermaid drawing starts at, in px. */
  mermaidHeight?: number;
  /** A chart drawn by the caller, when it has its own renderer. */
  renderChart?: (chart: TCopilotChart) => ReactNode;
  /** Controls the host puts in the view's own header row (a Place menu, say). */
  actions?: ReactNode;
  className?: string;
};

/**
 * The chart a visual holds, drawn by the app's own card.
 *
 * `renderChart` lets a surface supply its own drawing (the chat's answer view
 * does); otherwise the registered renderer is used, and the card itself is the
 * last resort — so a chart is never a blank box on any surface.
 */
const ChartCardFallback: FC<{ chart: TCopilotChart }> = (props) => <CopilotChartCard chart={props.chart} />;

export function VisualChart(props: { chart: TCopilotChart; renderChart?: (chart: TCopilotChart) => ReactNode }) {
  const { chart, renderChart } = props;
  // Typed as a function taking the spec, so each candidate is narrowed on use.
  const Renderer: ((chart: TCopilotChart) => ReactNode) | null =
    renderChart ?? (getCopilotChartRenderer() ? (spec) => getCopilotChartRenderer()!({ chart: spec }) : null);
  return (
    <div className="w-full" data-chart-kind={chart.kind} data-testid="visual-chart">
      {Renderer ? Renderer(chart) : <ChartCardFallback chart={chart} />}
    </div>
  );
}

/** The header every kind shares: what it is, its caption, and the host's actions. */
function VisualHeader(props: { label: string; caption?: string; actions?: ReactNode }) {
  const { label, caption, actions } = props;
  return (
    <figcaption className="mb-1 flex flex-wrap items-center gap-1.5 text-caption-sm-regular text-tertiary">
      <span className="text-caption-sm-medium text-secondary">{label}</span>
      {caption && <span className="min-w-0 truncate">{caption}</span>}
      {actions && <span className="ml-auto flex items-center gap-1">{actions}</span>}
    </figcaption>
  );
}

/** One visual, drawn the way every surface draws it. */
export function VisualPreview(props: Props) {
  const { visual, mermaidHeight, renderChart, actions, className } = props;
  const caption = visual.caption?.trim() ?? "";
  const wrapper = className ? `min-w-0 ${className}` : "min-w-0";

  if (visual.kind === "mermaid" && visual.diagram) {
    return (
      <figure className={wrapper} data-testid="visual-preview-mermaid">
        <VisualHeader label="Mermaid diagram" caption={caption} actions={actions} />
        <div style={{ minHeight: mermaidHeight }}>
          <MermaidDiagramView diagram={visual.diagram} className="rounded-sm border border-subtle p-2" />
        </div>
      </figure>
    );
  }

  if (visual.kind === "chart" && visual.chart) {
    return (
      <figure className={wrapper} data-testid="visual-preview-chart">
        <VisualHeader label={visual.chart.title || "Chart"} caption={caption} actions={actions} />
        <VisualChart chart={visual.chart} renderChart={renderChart} />
      </figure>
    );
  }

  if (visual.kind === "html" && visual.html) {
    // The frame's own title line is the header, so the host's controls sit on it
    // rather than floating below.
    return (
      <div className={wrapper} data-testid="visual-preview-html">
        <VisualFrame
          source={visual.html}
          minHeight={visual.minHeight}
          title={caption || "An interactive HTML document"}
          actions={actions}
        />
      </div>
    );
  }

  // Nothing drawable: say what it is, never draw an empty box.
  const fallback =
    caption ||
    (visual.kind === "chart" ? "A chart" : visual.kind === "mermaid" ? "A Mermaid diagram" : "An HTML visual");
  return (
    <p className={className ?? "text-caption-sm-regular text-tertiary"} data-testid="visual-preview-empty">
      {fallback}
    </p>
  );
}
