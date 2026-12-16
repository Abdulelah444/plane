/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { convertHTMLToMarkdown, stripCommentMarks } from "@plane/utils";

/**
 * Export a document as files a person can hand to someone else.
 *
 * The editor's stored HTML is already the plain fallback of every block (headings,
 * tables, lists), so Markdown and standalone HTML are built from that — the
 * export never needs to understand the blocks.
 */

const escapeHtml = (value: string): string =>
  (value || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

/** A filename-safe stem from a work item or page title. */
export const exportFileName = (title: string, extension: string): string => {
  const stem =
    (title || "document")
      .toLowerCase()
      .replace(/[^\w]+/g, "-")
      .replace(/^-+|-+$/g, "")
      .slice(0, 60) || "document";
  return `${stem}.${extension}`;
};

/**
 * A standalone HTML file: the document's own HTML with a small stylesheet, so a
 * table or a checklist still looks right when opened on its own.
 *
 * Scripts are never included: an HTML block's source is stored as escaped text,
 * and this wrapper adds nothing executable.
 */
export const documentToStandaloneHtml = (args: { title: string; html: string }): string => {
  const { title, html } = args;
  const exportHtml = stripCommentMarks(html || "<p></p>") || "<p></p>";
  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>${escapeHtml(title)}</title>
<style>
  :root { color-scheme: light dark; }
  body {
    margin: 0 auto;
    padding: 2rem 1.25rem 4rem;
    max-width: 46rem;
    font: 16px/1.6 system-ui, -apple-system, "Segoe UI", sans-serif;
    color: #1f2329;
    background: #fff;
  }
  h1, h2, h3, h4 { line-height: 1.25; margin: 1.6em 0 0.5em; }
  h1 { font-size: 1.9rem; }
  h2 { font-size: 1.4rem; border-bottom: 1px solid #e5e7eb; padding-bottom: 0.25rem; }
  h3 { font-size: 1.15rem; }
  p, li { margin: 0.5em 0; }
  ul, ol { padding-left: 1.4rem; }
  ul[data-type="taskList"] { list-style: none; padding-left: 0; }
  li[data-type="taskItem"] { display: flex; gap: 0.5rem; align-items: flex-start; }
  li[data-type="taskItem"] > label { margin-top: 0.2rem; }
  table { border-collapse: collapse; width: 100%; margin: 1em 0; font-size: 0.95rem; }
  th, td { border: 1px solid #e5e7eb; padding: 0.4rem 0.6rem; text-align: left; vertical-align: top; }
  thead th { background: #f8fafc; }
  code { background: #f1f5f9; padding: 0.1em 0.3em; border-radius: 3px; }
  pre { background: #f1f5f9; padding: 0.75rem; border-radius: 6px; overflow-x: auto; }
  blockquote { margin: 1em 0; padding-left: 0.9rem; border-left: 3px solid #e5e7eb; color: #475569; }
  @media (prefers-color-scheme: dark) {
    body { color: #e7ebf3; background: #0f1115; }
    h2 { border-color: #2a3344; }
    th, td { border-color: #2a3344; }
    thead th { background: #171b22; }
    code, pre { background: #171b22; }
    blockquote { border-color: #2a3344; color: #98a4b8; }
  }
</style>
</head>
<body>
<article>
${exportHtml}
</article>
</body>
</html>`;
};

/**
 * Turn HTML into Markdown, using the app's existing GFM converter.
 *
 * ``convert`` is injected so this module stays testable and the app keeps one
 * Markdown implementation (the editor's, with its custom-component metadata).
 */
export const documentToMarkdown = (
  html: string,
  convert: (args: { description_html: string }) => string = (args) =>
    convertHTMLToMarkdown({ description_html: args.description_html, metaData: defaultMetaData() })
): string => convert({ description_html: stripCommentMarks(html || "<p></p>") || "<p></p>" });

/** The metadata the converter expects when a document has no custom components. */
const defaultMetaData = (): Parameters<typeof convertHTMLToMarkdown>[0]["metaData"] =>
  ({
    customComponents: [],
    componentMentions: [],
  }) as unknown as Parameters<typeof convertHTMLToMarkdown>[0]["metaData"];

/** Trigger a browser download for a string. */
export const downloadText = (args: { filename: string; text: string; mime: string }): void => {
  const blob = new Blob([args.text], { type: args.mime });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = args.filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
};
