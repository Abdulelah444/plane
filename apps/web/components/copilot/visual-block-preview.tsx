/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { ReactNode } from "react";
// local imports
import { MermaidPreview } from "./mermaid-preview";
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
 * `data-block` is shown through the shared sandbox module rather than injected
 * as raw HTML. A Mermaid diagram is drawn in the sandboxed frame (see
 * `MermaidPreview`); a document is shown in that same frame (`VisualFrame`),
 * which is the only place its scripts run and the only way an author can tell
 * whether an interactive document works. A chart is drawn by `renderChart` when
 * the surface has one, and otherwise names itself.
 */
export const VisualBlockPreview = (props: Props) => {
  const { block, renderChart, className } = props;
  if (block.kind === "chart" && renderChart) return <>{renderChart(block)}</>;
  if (block.kind === "mermaid" && block.diagram) {
    return <MermaidPreview diagram={block.diagram} caption={block.caption} className={className} />;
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
