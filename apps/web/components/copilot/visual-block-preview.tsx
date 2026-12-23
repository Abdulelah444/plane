/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { ReactNode } from "react";
// local imports
import { VisualPreview } from "@/components/visuals/visual-preview";
import type { TVisualPreviewData } from "@/components/visuals/visual-preview";
import { VisualFrame } from "./visual-frame";

/** The visual kinds a template block can produce (see `template_blocks.py`). */
export type TVisualKind = "mermaid" | "chart" | "html";

/** One visual a generated section holds, as the renderer wrote it. */
export type TVisualBlock = {
  kind: TVisualKind;
  /** The block's caption — what a reader outside the editor is told. */
  caption: string;
  /** The Mermaid source, for `kind: "mermaid"`. */
  diagram?: string;
  /** A complete HTML document, for `kind: "html"`. */
  html?: string;
  /** The block's own frame height, in px, for `kind: "html"`. */
  minHeight?: number;
};

type Props = {
  block: TVisualBlock;
  /**
   * How this surface draws a chart, when it can. A chart is the one kind that
   * needs the app's own chart components; a surface without them shows the
   * caption, exactly as a reader outside the editor would.
   */
  renderChart?: (block: TVisualBlock) => ReactNode;
  className?: string;
};

/**
 * One visual from a generated section, drawn for a person to look at.
 *
 * This is the preview half of a template's visual block (plan 2d): a returned
 * `data-block` is shown through the shared viewers rather than injected as raw
 * HTML. A Mermaid diagram goes through the *same* renderer the editor's Mermaid
 * node view uses (`MermaidDiagramView`, plan 3/8) — never a second copy — so a
 * diagram looks the same before it is accepted as after. A document is shown in
 * the sandboxed frame (`VisualFrame`), the only place its scripts run and the
 * only way an author can tell whether an interactive document works. A chart is
 * drawn by `renderChart` when the surface has one, and otherwise by the app's
 * own chart card.
 */
export const VisualBlockPreview = (props: Props) => {
  const { block, renderChart, className } = props;
  if (block.kind === "chart" && renderChart) return <>{renderChart(block)}</>;
  if (block.kind === "mermaid" && block.diagram) {
    const visual: TVisualPreviewData = {
      kind: "mermaid",
      diagram: block.diagram,
      caption: block.caption,
    };
    return <VisualPreview visual={visual} mermaidHeight={block.minHeight ?? 160} className={className} />;
  }
  if (block.kind === "html" && block.html) {
    return <VisualFrame source={block.html} minHeight={block.minHeight} title={block.caption} className={className} />;
  }
  return (
    <p className={className ?? "text-caption-sm-regular text-tertiary"}>
      {block.caption || (block.kind === "chart" ? "A chart" : "A Mermaid diagram")}
    </p>
  );
};
