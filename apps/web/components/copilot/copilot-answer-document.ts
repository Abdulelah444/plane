/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { TAICopilotToolResult } from "@plane/types";
import { type TCopilotAnswerWorkItem, answerWorkItems, answerSources } from "./copilot-answer";
import { chipHref } from "./copilot-result-utils";

/**
 * "Insert into page" and "Save as page" for a copilot answer.
 *
 * One answer becomes one document, rendered twice because Plane stores two
 * shapes (see AGENTS.md): work-item descriptions are an HTML string, while
 * `Page.description_json` is ProseMirror JSON. Both are built from the same
 * Markdown so the two never drift.
 */

/** An inline markdown run: plain text, or text with one simple mark. */
type TInline = { text: string; bold?: boolean; italic?: boolean; code?: boolean; link?: string };

/** One block of the answer document. */
export type TAnswerBlock =
  | { type: "heading"; level: 2 | 3; text: string }
  | { type: "paragraph"; inline: TInline[] }
  | { type: "bullet"; items: TInline[][] }
  | { type: "ordered"; items: TInline[][] }
  | { type: "code"; text: string }
  | { type: "table"; header: string[]; rows: string[][] }
  | { type: "work-items"; items: TCopilotAnswerWorkItem[]; hrefs: (string | undefined)[]; labels: string[] };

export type TAnswerDocument = {
  title: string;
  blocks: TAnswerBlock[];
  /** The entities the answer used, as plain lines at the end. */
  sources: string[];
};

const escapeHtml = (value: string): string =>
  value.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

/** Split a line into inline runs for the small markdown subset the chat emits. */
function parseInline(line: string): TInline[] {
  const runs: TInline[] = [];
  const pattern = /(\*\*[^*]+\*\*|`[^`]+`|\[[^\]]+\]\([^)]+\)|\*[^*]+\*)/g;
  let cursor = 0;
  for (const match of line.matchAll(pattern)) {
    const index = match.index ?? 0;
    if (index > cursor) runs.push({ text: line.slice(cursor, index) });
    const token = match[0];
    if (token.startsWith("**")) runs.push({ text: token.slice(2, -2), bold: true });
    else if (token.startsWith("`")) runs.push({ text: token.slice(1, -1), code: true });
    else if (token.startsWith("[")) {
      const link = /^\[([^\]]+)\]\(([^)]+)\)$/.exec(token);
      runs.push(link ? { text: link[1], link: link[2] } : { text: token });
    } else runs.push({ text: token.slice(1, -1), italic: true });
    cursor = index + token.length;
  }
  if (cursor < line.length) runs.push({ text: line.slice(cursor) });
  return runs.length > 0 ? runs : [{ text: "" }];
}

const splitRow = (line: string): string[] =>
  line
    .replace(/^\|/, "")
    .replace(/\|$/, "")
    .split("|")
    .map((cell) => cell.trim());

/** Parse the answer's Markdown into blocks (headings, lists, code, tables, paragraphs). */
export function parseAnswerMarkdown(markdown: string): TAnswerBlock[] {
  const blocks: TAnswerBlock[] = [];
  const lines = markdown.replace(/\r\n/g, "\n").split("\n");
  let index = 0;
  while (index < lines.length) {
    const line = lines[index];
    if (!line.trim()) {
      index += 1;
      continue;
    }
    const heading = /^(#{1,3})\s+(.*)$/.exec(line);
    if (heading) {
      blocks.push({ type: "heading", level: heading[1].length === 1 ? 2 : 3, text: heading[2].trim() });
      index += 1;
      continue;
    }
    if (line.trim().startsWith("```")) {
      const body: string[] = [];
      index += 1;
      while (index < lines.length && !lines[index].trim().startsWith("```")) {
        body.push(lines[index]);
        index += 1;
      }
      index += 1;
      blocks.push({ type: "code", text: body.join("\n") });
      continue;
    }
    if (/^\s*\|.*\|\s*$/.test(line) && index + 1 < lines.length && /^\s*\|[\s:-]+\|/.test(lines[index + 1])) {
      const header = splitRow(line);
      const rows: string[][] = [];
      index += 2;
      while (index < lines.length && /^\s*\|.*\|\s*$/.test(lines[index])) {
        rows.push(splitRow(lines[index]));
        index += 1;
      }
      blocks.push({ type: "table", header, rows });
      continue;
    }
    if (/^\s*[-*]\s+/.test(line)) {
      const items: TInline[][] = [];
      while (index < lines.length && /^\s*[-*]\s+/.test(lines[index])) {
        items.push(parseInline(lines[index].replace(/^\s*[-*]\s+/, "")));
        index += 1;
      }
      blocks.push({ type: "bullet", items });
      continue;
    }
    if (/^\s*\d+[.)]\s+/.test(line)) {
      const items: TInline[][] = [];
      while (index < lines.length && /^\s*\d+[.)]\s+/.test(lines[index])) {
        items.push(parseInline(lines[index].replace(/^\s*\d+[.)]\s+/, "")));
        index += 1;
      }
      blocks.push({ type: "ordered", items });
      continue;
    }
    // A paragraph runs until a blank line or the start of another block.
    const paragraph: string[] = [];
    while (
      index < lines.length &&
      lines[index].trim() &&
      !/^(#{1,3})\s+/.test(lines[index]) &&
      !/^\s*[-*]\s+/.test(lines[index]) &&
      !/^\s*\d+[.)]\s+/.test(lines[index]) &&
      !lines[index].trim().startsWith("```") &&
      !/^\s*\|.*\|\s*$/.test(lines[index])
    ) {
      paragraph.push(lines[index]);
      index += 1;
    }
    blocks.push({ type: "paragraph", inline: parseInline(paragraph.join(" ")) });
  }
  return blocks;
}

/** A short page title from the answer: its first line, trimmed. */
export function answerTitle(markdown: string, fallback: string): string {
  const first = markdown
    .split("\n")
    .map((line) => line.replace(/^#+\s*/, "").trim())
    .find((line) => line.length > 0);
  if (!first) return fallback;
  return first.length > 80 ? `${first.slice(0, 77)}…` : first;
}

/** Build the page-ready document from an answer and the tool results behind it. */
export function answerDocument(args: {
  workspaceSlug: string;
  content: string;
  results: TAICopilotToolResult[];
  resolveProjectId: (ref?: string) => string | undefined;
  fallbackTitle: string;
  includeSources: boolean;
}): TAnswerDocument {
  const { workspaceSlug, content, results, resolveProjectId, fallbackTitle, includeSources } = args;
  const blocks = parseAnswerMarkdown(content);
  const items = answerWorkItems(results);
  if (items.length > 0) {
    blocks.push({
      type: "work-items",
      items,
      hrefs: items.map((item) =>
        item.projectId
          ? chipHref(workspaceSlug, resolveProjectId(item.projectId), {
              kind: "issue",
              id: item.id,
              label: item.identifier,
            })
          : undefined
      ),
      labels: items.map((item) => [item.identifier, item.name].filter(Boolean).join(" ")),
    });
  }
  const sources = includeSources
    ? answerSources(workspaceSlug, results, resolveProjectId).map((source) => source.label)
    : [];
  return { title: answerTitle(content, fallbackTitle), blocks, sources };
}

/** Render inline runs as HTML. */
function inlineHtml(runs: TInline[]): string {
  return runs
    .map((run) => {
      let html = run.code ? `<code>${escapeHtml(run.text)}</code>` : escapeHtml(run.text);
      if (run.bold) html = `<strong>${html}</strong>`;
      if (run.italic) html = `<em>${html}</em>`;
      if (run.link && /^(https?:\/\/|\/)/.test(run.link)) html = `<a href="${escapeHtml(run.link)}">${html}</a>`;
      return html;
    })
    .join("");
}

/**
 * Render the document as an HTML fragment for a work-item description.
 *
 * A work item stores an HTML string, so this is what `Insert into page` writes
 * into a selected work item's description (the same shape the copilot's own
 * `insert_html_block` writes today).
 */
export function answerHtml(document: TAnswerDocument): string {
  const parts: string[] = [`<h2>${escapeHtml(document.title)}</h2>`];
  for (const block of document.blocks) {
    switch (block.type) {
      case "heading":
        parts.push(block.level === 2 ? `<h2>${escapeHtml(block.text)}</h2>` : `<h3>${escapeHtml(block.text)}</h3>`);
        break;
      case "paragraph":
        parts.push(`<p>${inlineHtml(block.inline)}</p>`);
        break;
      case "bullet":
        parts.push(`<ul>${block.items.map((item) => `<li><p>${inlineHtml(item)}</p></li>`).join("")}</ul>`);
        break;
      case "ordered":
        parts.push(`<ol>${block.items.map((item) => `<li><p>${inlineHtml(item)}</p></li>`).join("")}</ol>`);
        break;
      case "code":
        parts.push(`<pre><code>${escapeHtml(block.text)}</code></pre>`);
        break;
      case "table": {
        const head = block.header.map((cell) => `<th><p>${escapeHtml(cell)}</p></th>`).join("");
        const body = block.rows
          .map((row) => `<tr>${row.map((cell) => `<td><p>${escapeHtml(cell)}</p></td>`).join("")}</tr>`)
          .join("");
        parts.push(`<table><tbody><tr>${head}</tr>${body}</tbody></table>`);
        break;
      }
      case "work-items":
        parts.push(
          `<ul>${block.items
            .map((item, index) => {
              const href = block.hrefs[index];
              const label = escapeHtml(block.labels[index] || item.name);
              const state = item.stateName ? ` — ${escapeHtml(item.stateName)}` : "";
              return `<li><p>${href ? `<a href="${escapeHtml(href)}">${label}</a>` : label}${state}</p></li>`;
            })
            .join("")}</ul>`
        );
        break;
    }
  }
  if (document.sources.length > 0) {
    parts.push(
      `<h3>Sources</h3><ul>${document.sources.map((label) => `<li><p>${escapeHtml(label)}</p></li>`).join("")}</ul>`
    );
  }
  return parts.join("");
}

/** ProseMirror text nodes for inline runs. */
type TPmText = { type: "text"; text: string; marks?: { type: string; attrs?: Record<string, unknown> }[] };
type TPmNode = { type: string; attrs?: Record<string, unknown>; content?: TPmNode[]; text?: string };

function inlinePm(runs: TInline[]): TPmText[] {
  return runs
    .filter((run) => run.text.length > 0)
    .map((run) => {
      const marks: NonNullable<TPmText["marks"]> = [];
      if (run.bold) marks.push({ type: "bold" });
      if (run.italic) marks.push({ type: "italic" });
      if (run.code) marks.push({ type: "code" });
      if (run.link && /^(https?:\/\/|\/)/.test(run.link)) marks.push({ type: "link", attrs: { href: run.link } });
      return marks.length > 0 ? { type: "text", text: run.text, marks } : { type: "text", text: run.text };
    });
}

const paragraph = (runs: TInline[]): TPmNode => {
  const content = inlinePm(runs);
  return content.length > 0 ? { type: "paragraph", content } : { type: "paragraph" };
};

/**
 * Render the document as ProseMirror JSON for `Page.description_json`.
 *
 * Module and Page bodies are JSON documents; a page created from an answer is
 * written in this shape (never as HTML), so the editor opens it as a real page
 * and not as one opaque blob of markup.
 */
export function answerProseMirror(document: TAnswerDocument): TPmNode {
  const content: TPmNode[] = [
    { type: "heading", attrs: { level: 2 }, content: [{ type: "text", text: document.title }] },
  ];
  for (const block of document.blocks) {
    switch (block.type) {
      case "heading":
        content.push({
          type: "heading",
          attrs: { level: block.level },
          content: [{ type: "text", text: block.text }],
        });
        break;
      case "paragraph":
        content.push(paragraph(block.inline));
        break;
      case "bullet":
      case "ordered":
        content.push({
          type: block.type === "bullet" ? "bulletList" : "orderedList",
          content: block.items.map((item) => ({ type: "listItem", content: [paragraph(item)] })),
        });
        break;
      case "code":
        content.push({ type: "codeBlock", content: [{ type: "text", text: block.text }] });
        break;
      case "table": {
        const row = (cells: string[], header: boolean): TPmNode => ({
          type: "tableRow",
          content: cells.map((cell) => ({
            type: header ? "tableHeader" : "tableCell",
            content: [paragraph([{ text: cell }])],
          })),
        });
        content.push({
          type: "table",
          content: [row(block.header, true), ...block.rows.map((cells) => row(cells, false))],
        });
        break;
      }
      case "work-items":
        content.push({
          type: "bulletList",
          content: block.items.map((item, index) => {
            const runs: TInline[] = [];
            const href = block.hrefs[index];
            if (href) runs.push({ text: block.labels[index] || item.name, link: href });
            else runs.push({ text: block.labels[index] || item.name });
            if (item.stateName) runs.push({ text: ` — ${item.stateName}` });
            return { type: "listItem", content: [paragraph(runs)] };
          }),
        });
        break;
    }
  }
  if (document.sources.length > 0) {
    content.push({
      type: "heading",
      attrs: { level: 3 },
      content: [{ type: "text", text: "Sources" }],
    });
    content.push({
      type: "bulletList",
      content: document.sources.map((label) => ({ type: "listItem", content: [paragraph([{ text: label }])] })),
    });
  }
  return { type: "doc", content };
}
