/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

/**
 * Mermaid, rendered in the host document rather than an iframe.
 *
 * Once Mermaid has parsed a definition its output is inert SVG: text, shapes
 * and classes, with no scripts and no event handlers. That is what lets it live
 * in the page and inherit the app's theme, instead of needing the sandbox the
 * HTML block uses. The one thing Mermaid does *not* give us for free is safety
 * from a bad definition, so a parse failure is always shown — the source plus
 * the error — and never as a blank box.
 */

import type { THtmlBlockTheme } from "./sandbox";

/** What Mermaid needs to draw a diagram on the app's surface. */
export type TMermaidThemeVariables = {
  background: string;
  primaryColor: string;
  primaryTextColor: string;
  primaryBorderColor: string;
  secondaryColor: string;
  tertiaryColor: string;
  lineColor: string;
  textColor: string;
  nodeBorder: string;
  clusterBkg: string;
  clusterBorder: string;
  edgeLabelBackground: string;
  actorBkg: string;
  actorBorder: string;
  actorTextColor: string;
  signalColor: string;
  signalTextColor: string;
  labelBoxBkgColor: string;
  labelBoxBorderColor: string;
  labelTextColor: string;
  noteBkgColor: string;
  noteBorderColor: string;
  noteTextColor: string;
  pie1: string;
  pie2: string;
  pie3: string;
  pie4: string;
  pie5: string;
  pie6: string;
  pieStrokeColor: string;
  pieOuterStrokeColor: string;
  pieTitleTextColor: string;
  pieSectionTextColor: string;
  pieLegendTextColor: string;
};

/**
 * Mermaid theme variables per theme, using the app's own palette tokens so a
 * diagram sits on the page instead of clashing with it. Kept as literals rather
 * than CSS variables: Mermaid reads these at render time as concrete colours.
 */
export const MERMAID_THEME_VARIABLES: Record<THtmlBlockTheme, TMermaidThemeVariables> = {
  light: {
    background: "#ffffff",
    primaryColor: "#eef2ff",
    primaryTextColor: "#1f2329",
    primaryBorderColor: "#c7ccf9",
    secondaryColor: "#f4f5f8",
    tertiaryColor: "#fafafa",
    lineColor: "#6b7280",
    textColor: "#1f2329",
    nodeBorder: "#c7ccf9",
    clusterBkg: "#fafafa",
    clusterBorder: "#e4e4e7",
    edgeLabelBackground: "#ffffff",
    actorBkg: "#eef2ff",
    actorBorder: "#c7ccf9",
    actorTextColor: "#1f2329",
    signalColor: "#1f2329",
    signalTextColor: "#1f2329",
    labelBoxBkgColor: "#eef2ff",
    labelBoxBorderColor: "#c7ccf9",
    labelTextColor: "#1f2329",
    noteBkgColor: "#fef3c7",
    noteBorderColor: "#fcd34d",
    noteTextColor: "#1f2329",
    pie1: "#3f76ff",
    pie2: "#f59e0b",
    pie3: "#16a34a",
    pie4: "#dc2626",
    pie5: "#8b5cf6",
    pie6: "#0891b2",
    pieStrokeColor: "#ffffff",
    pieOuterStrokeColor: "#e4e4e7",
    pieTitleTextColor: "#1f2329",
    pieSectionTextColor: "#ffffff",
    pieLegendTextColor: "#1f2329",
  },
  dark: {
    background: "#181818",
    primaryColor: "#262b3d",
    primaryTextColor: "#e4e4e7",
    primaryBorderColor: "#3d4668",
    secondaryColor: "#1f1f22",
    tertiaryColor: "#141416",
    lineColor: "#9ca3af",
    textColor: "#e4e4e7",
    nodeBorder: "#3d4668",
    clusterBkg: "#141416",
    clusterBorder: "#2e2e33",
    edgeLabelBackground: "#181818",
    actorBkg: "#262b3d",
    actorBorder: "#3d4668",
    actorTextColor: "#e4e4e7",
    signalColor: "#e4e4e7",
    signalTextColor: "#e4e4e7",
    labelBoxBkgColor: "#262b3d",
    labelBoxBorderColor: "#3d4668",
    labelTextColor: "#e4e4e7",
    noteBkgColor: "#3f3a1f",
    noteBorderColor: "#6b5d2a",
    noteTextColor: "#e4e4e7",
    pie1: "#5b8bff",
    pie2: "#f59e0b",
    pie3: "#22c55e",
    pie4: "#ef4444",
    pie5: "#a78bfa",
    pie6: "#22d3ee",
    pieStrokeColor: "#181818",
    pieOuterStrokeColor: "#2e2e33",
    pieTitleTextColor: "#e4e4e7",
    pieSectionTextColor: "#181818",
    pieLegendTextColor: "#e4e4e7",
  },
};

/**
 * Whether a definition has anything worth drawing. A whitespace-only definition
 * is not an error: it is an insert that has not been filled in yet.
 */
export const hasDiagramSource = (diagram: string | undefined | null): boolean =>
  typeof diagram === "string" && diagram.trim().length > 0;

/** A short, readable message from whatever a parser threw. */
export const mermaidErrorMessage = (error: unknown): string => {
  if (!error) return "The diagram could not be parsed";
  if (typeof error === "string") return error.trim() || "The diagram could not be parsed";
  if (typeof error === "object" && "message" in error) {
    const message = (error as { message?: unknown }).message;
    if (typeof message === "string" && message.trim()) return message.trim();
  }
  return "The diagram could not be parsed";
};

/** Mermaid's own config, as this block hands it to `mermaid.initialize`. */
export const mermaidConfigFor = (theme: THtmlBlockTheme): Record<string, unknown> => ({
  startOnLoad: false,
  // `base` takes our variables verbatim; the named themes would override them.
  theme: "base",
  themeVariables: MERMAID_THEME_VARIABLES[theme],
  // Defensive: Mermaid output is inert anyway, and these stay off regardless.
  securityLevel: "strict",
  fontFamily: "inherit",
  flowchart: { htmlLabels: false },
  sequence: { useMaxWidth: true },
});

export type TMermaidParseResult = { ok: true } | { ok: false; error: string };

/**
 * Parse a definition, reporting the failure instead of throwing.
 *
 * `parse` is injected rather than imported so the error path can be covered in
 * tests without loading Mermaid's browser-only bundle, and so the node view
 * loads that bundle only when it actually has a diagram to draw.
 */
export const parseMermaid = async (
  source: string,
  parse: (text: string) => Promise<unknown>
): Promise<TMermaidParseResult> => {
  if (!hasDiagramSource(source)) return { ok: true };
  try {
    await parse(source);
    return { ok: true };
  } catch (error) {
    return { ok: false, error: mermaidErrorMessage(error) };
  }
};
