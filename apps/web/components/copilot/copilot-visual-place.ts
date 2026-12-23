/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { TCopilotVisual } from "@plane/types";

/**
 * Placing a visual the model showed in the conversation.
 *
 * A visual in the chat (a ```mermaid or ```html fence) is only a preview: it
 * costs nothing and writes nothing. Placing it is the approved write, and it
 * takes exactly one path — the server's `insert_visual` tool, the same one the
 * model calls itself — so a visual placed from the chat is byte-identical to one
 * the model wrote, and is undoable the same way.
 *
 * This module is pure: it finds the visuals in an answer and builds the request
 * a Place menu sends. The store owns the request; the panel owns the rendering.
 */

/** What the chat draws, and therefore can place. */
export type TChatVisualKind = TCopilotVisual["kind"];

/** The content of a placed visual: exactly what `insert_visual` takes. */
export type TChatVisualSource = TCopilotVisual;

/** Where a visual goes from the chat. */
export type TPlaceTarget = "work_item" | "page" | "vault";

/** What the Place menu asks the store to do. */
export type TPlaceVisualArgs = {
  /** The visual itself, as the fence holds it. */
  source: TChatVisualSource;
  target: TPlaceTarget;
  /** `work_item`: the identifier (PROJ-12) the description gains the visual. */
  identifier?: string;
  /** `work_item` a caption the person typed for the block. */
  caption?: string;
};

/** The outcome of one placement, as the menu reports it. */
export type TPlaceOutcome = { ok: true; message: string } | { ok: false; message: string };

/** One visual fence found in an answer's Markdown. */
export type TChatVisualFence = {
  /** The fence's language as written (`mermaid`, `mmd`, `html`). */
  language: string;
  /** The fenced block's content, verbatim. */
  code: string;
  /** The block the fence appeared in, in whole-answer order. */
  index: number;
  /** A short line above the fence, when it reads like a caption. */
  caption?: string;
};

/** The heading a placed page gets when the visual has no caption of its own. */
export const VISUAL_PAGE_TITLE = "A visual from the copilot";

/** The fence languages the chat draws instead of showing as code. */
const VISUAL_FENCE_LANGUAGES = new Set(["mermaid", "mmd", "html"]);

/** The Mermaid statement keywords, so a fence that is really prose is not drawn. */
const MERMAID_KEYWORDS = new Set([
  "graph",
  "flowchart",
  "sequenceDiagram",
  "classDiagram",
  "stateDiagram",
  "stateDiagram-v2",
  "erDiagram",
  "gantt",
  "pie",
  "journey",
  "mindmap",
  "timeline",
  "quadrantChart",
  "requirementDiagram",
  "gitGraph",
  "C4Context",
  "sankey-beta",
  "xychart-beta",
  "block-beta",
  "packet-beta",
  "architecture-beta",
]);

const FENCE = "```";

/** The language token of a fence's info string (`mermaid title="x"` -> `mermaid`). */
const fenceLanguage = (info: string): string => (info.trim().split(/\s+/)[0] ?? "").toLowerCase();

/** The line above a fence, when it reads like a caption rather than prose. */
function captionNear(lines: string[], opening: number): string | undefined {
  let index = opening - 1;
  while (index >= 0 && !lines[index].trim()) index -= 1;
  if (index < 0) return undefined;
  const text = lines[index].trim();
  if (text.startsWith(FENCE) || text.startsWith("|") || text.startsWith(">") || text.length > 120) return undefined;
  if (/[.!?]$/.test(text)) return undefined;
  return text.replace(/^#+/, "").replace(/\*/g, "").trim() || undefined;
}

/** Whether a definition starts with a Mermaid statement. */
export function isMermaidSource(source: string): boolean {
  const first = source
    .split("\n")
    .map((line) => line.trim())
    .find((line) => line.length > 0 && !line.startsWith("%%"));
  if (!first) return false;
  return MERMAID_KEYWORDS.has(first.split(/\s+/)[0] ?? "");
}

/**
 * The visuals in an answer's Markdown, in order.
 *
 * Mirrors `plane.utils.copilot.visual_fences.visual_fences` on the server: the
 * chat draws with this while streaming and with the server's record after a
 * reload, and the two must agree. An unclosed, empty or non-visual fence is
 * ordinary code and is never promoted into a drawing.
 */
export function visualFences(markdown: string): TChatVisualFence[] {
  const lines = (markdown ?? "").replace(/\r\n/g, "\n").split("\n");
  const found: TChatVisualFence[] = [];
  let index = 0;
  let position = 0;
  while (position < lines.length) {
    if (!lines[position].trim().startsWith(FENCE)) {
      position += 1;
      continue;
    }
    const opening = position;
    const language = fenceLanguage(lines[position].trim().slice(FENCE.length));
    position += 1;
    while (position < lines.length && !lines[position].trim().startsWith(FENCE)) position += 1;
    const closed = position < lines.length;
    const body = lines.slice(opening + 1, position);
    if (closed) position += 1;
    if (closed && VISUAL_FENCE_LANGUAGES.has(language) && body.some((line) => line.trim())) {
      found.push({ language, code: body.join("\n"), index, caption: captionNear(lines, opening) });
    }
    index += 1;
  }
  return found;
}

/**
 * The visual a fence holds, or `null` when it is not one.
 *
 * A Mermaid fence must open with a real statement — a fence of prose labelled
 * `mermaid` is shown as the code it is, not as a broken diagram.
 */
export function visualFromFence(code: string, language: string, caption?: string): TChatVisualSource | null {
  const name = (language ?? "").trim().toLowerCase();
  const source = (code ?? "").trim();
  if (!source) return null;
  const captioned = caption?.trim() ? { caption: caption.trim() } : {};
  if (name === "mermaid" || name === "mmd") {
    if (!isMermaidSource(source)) return null;
    return { kind: "mermaid", diagram: source, ...captioned };
  }
  if (name === "html") return { kind: "html", html: code, ...captioned };
  return null;
}

/** The `insert_visual` arguments that place one visual in a work item. */
export function insertVisualArguments(
  source: TChatVisualSource,
  identifier: string,
  caption?: string
): Record<string, unknown> {
  const blockCaption = caption?.trim() || source.caption?.trim() || undefined;
  return {
    target: "work_item",
    identifier: identifier.trim(),
    kind: source.kind,
    ...(blockCaption ? { caption: blockCaption } : {}),
    ...(source.kind === "mermaid" ? { mermaid: source.diagram } : {}),
    ...(source.kind === "chart" ? { chart: source.chart } : {}),
    ...(source.kind === "html" ? { html: source.html } : {}),
  };
}

/** The page a placed visual opens as: its caption, else the shared default. */
export function visualPageName(source: TChatVisualSource): string {
  const caption = source.caption?.trim();
  if (caption) return caption.slice(0, 120);
  if (source.kind === "mermaid") return "A Mermaid diagram";
  if (source.kind === "chart") return "A chart";
  return VISUAL_PAGE_TITLE;
}
