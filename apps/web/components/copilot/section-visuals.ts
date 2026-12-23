/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { TVisualBlock, TVisualKind } from "./visual-block-preview";

/** One visual in a section, with the block id it was stored under. */
export type TSectionVisual = { id: string; visual: TVisualBlock };

/**
 * The visuals a generated section holds, read from the rendered HTML.
 *
 * A visual block is the same `div[data-block]` the editor writes, and its data
 * lives in `data-block-data` (the escaped JSON `copilot.visuals` emits). The
 * generation panel shows those blocks through the shared sandbox viewer — a
 * preview is the only way an author can tell whether an interactive document
 * works — and everything else exactly as the renderer wrote it.
 */

/** One opening `data-block` tag, with everything a block needs to be read. */
const BLOCK_OPEN = /<div\b[^>]*\bdata-block\s*=\s*"true"[^>]*>/gi;
const ATTRIBUTE = /([\w:-]+)\s*=\s*"([^"]*)"/g;

/** The attributes of one opening tag, from its raw text. */
const attributesOf = (tag: string): Record<string, string> => {
  const attributes: Record<string, string> = {};
  for (const match of tag.matchAll(ATTRIBUTE)) attributes[match[1]] = match[2];
  return attributes;
};

/** The JSON an attribute holds: the renderer html-escapes it, quote included. */
const decode = (value: string): string => {
  if (typeof document === "undefined") {
    return value
      .replace(/&quot;/g, '"')
      .replace(/&#x27;/g, "'")
      .replace(/&#39;/g, "'")
      .replace(/&lt;/g, "<")
      .replace(/&gt;/g, ">")
      .replace(/&amp;/g, "&");
  }
  const element = document.createElement("textarea");
  element.innerHTML = value;
  return element.value;
};

const kindOf = (attributes: Record<string, string>, data: Record<string, unknown>): TVisualKind | null => {
  const blockKind = attributes["data-block-kind"] || "";
  if (blockKind === "mermaid" || blockKind === "chart") return blockKind;
  if (blockKind !== "htmlBlock") return null;
  const stated = String(data.kindOf ?? "html");
  return stated === "mermaid" || stated === "chart" ? stated : "html";
};

/** One block's `data-block-data`, as the visual the preview draws. */
export const visualOfAttributes = (
  attributes: Record<string, string>
): { visual: TVisualBlock; id: string; content: string } | null => {
  let data: Record<string, unknown>;
  try {
    data = JSON.parse(decode(attributes["data-block-data"] ?? "")) as Record<string, unknown>;
  } catch {
    return null;
  }
  if (!data || typeof data !== "object") return null;
  const kind = kindOf(attributes, data);
  if (!kind) return null;

  const caption = String(data.caption || data.title || "").trim();
  const content = typeof data.html === "string" ? data.html : "";
  const id = attributes["data-block-id"] || kind;
  if (kind === "mermaid") {
    return {
      visual: { kind, caption, diagram: typeof data.diagram === "string" ? data.diagram : "" },
      id,
      content,
    };
  }
  if (kind === "html") {
    if (typeof data.ref === "string" && data.ref) {
      // A document stored in the Vault is loaded by the editor's own block,
      // which resolves the reference against its project.
      return {
        visual: { kind, caption: caption || "An interactive document stored in the project Vault." },
        id,
        content,
      };
    }
    const minHeight = Number(attributes["data-block-min-height"] || 0);
    return { visual: { kind, caption, html: content, minHeight: minHeight || undefined }, id, content };
  }
  return { visual: { kind, caption }, id, content };
};

/**
 * The visuals in a section's rendered HTML, and everything else.
 *
 * `rest` is the renderer's own HTML with the visual blocks' *content* removed
 * (their source must never be injected as markup); `visuals` is what to draw
 * through the sandbox viewer, in document order.
 */
export const visualBlocksIn = (html: string): { visuals: TSectionVisual[]; rest: string } => {
  if (!html.includes("data-block")) return { visuals: [], rest: html };

  const visuals: TSectionVisual[] = [];
  let rest = "";
  let cursor = 0;
  for (const opener of html.matchAll(BLOCK_OPEN)) {
    const start = opener.index;
    const open = visualOfAttributes(attributesOf(opener[0]));
    if (!open) continue;
    // The block is replaced by the viewer, so neither its element nor its
    // readable fallback reaches the page: the viewer draws the caption itself.
    // A block with no closing tag is left alone rather than cut mid-document.
    const close = html.indexOf("</div>", start + opener[0].length);
    if (close === -1) continue;
    visuals.push({ id: open.id, visual: open.visual });
    rest += html.slice(cursor, start);
    cursor = close + "</div>".length;
  }
  rest += html.slice(cursor);
  return { visuals, rest };
};
