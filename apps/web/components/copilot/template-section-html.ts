/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { TProjectTemplate } from "@plane/types";
import type { TGenerationRun, TGenerationSection } from "@plane/services";

export const escapeHtml = (text: string): string =>
  text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

export const escapeAttr = (text: string): string => escapeHtml(text).replace(/"/g, "&quot;");
/**
 * Render a template as ``templateSection`` nodes: each section is a
 * ``<section>`` carrying only the template id + section id + status, wrapping an
 * ``<h2>`` (the heading) and an empty body. No prompt, rules or hint text is ever
 * written into the document — the prompt lives in the template DB row.
 */
export function templateSectionsToHtml(template: TProjectTemplate): string {
  return template.sections
    .map((section) => {
      const heading = (section.heading || "").trim();
      const sectionId = section.key || section.id || `${section.order ?? 0}`;
      return (
        `<section data-template-section="true" data-template-id="${escapeAttr(template.id)}" ` +
        `data-section-id="${escapeAttr(String(sectionId))}" data-status="empty">` +
        `<h2>${escapeHtml(heading)}</h2><p></p></section>`
      );
    })
    .join("");
}

/** A section's body: everything after its leading ``<h2>`` heading, without the closing tag. */
const sectionBody = (html: string): string => {
  const match = /<h2[^>]*>[\s\S]*?<\/h2>([\s\S]*)$/i.exec(html);
  const body = match ? match[1] : html;
  return body.replace(/<\/section>\s*$/i, "");
};

/**
 * Merge a finished generation run into the editor's current HTML, in one write.
 *
 * Accept never replaces the document: free text outside any template section
 * stays at the top; a section the user typed in keeps its body unless they chose
 * "Replace my text"; a discarded section stays as an empty section with its
 * placeholder; a failed section stays as an empty section marked failed; an
 * accepted section gets its draft. Everything is returned as one HTML string so
 * the host writes it in a single editor transaction.
 */
export function mergeGeneratedSections(
  currentHtml: string,
  run: TGenerationRun,
  templateId: string,
  useGenerated: Record<string, boolean>,
  discarded: Record<string, boolean>
): string {
  // Split the current document into free text (top) and the existing sections.
  const freeText: string[] = [];
  const existingByKey = new Map<string, string>();
  const seen = new Set<string>();
  const sectionRe = /<section\b[^>]*data-template-section[^>]*>[\s\S]*?<\/section>/gi;
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  while ((match = sectionRe.exec(currentHtml)) !== null) {
    freeText.push(currentHtml.slice(lastIndex, match.index));
    const idMatch = /data-section-id="([^"]*)"/i.exec(match[0]);
    if (idMatch) existingByKey.set(idMatch[1], match[0]);
    lastIndex = sectionRe.lastIndex;
  }
  freeText.push(currentHtml.slice(lastIndex));

  const renderSection = (section: TGenerationSection): string => {
    const heading = escapeHtml(section.heading);
    const id = escapeAttr(section.key);
    const open = `<section data-template-section="true" data-template-id="${escapeAttr(templateId)}" data-section-id="${id}"`;
    if (discarded[section.key]) {
      return `${open} data-status="empty"><h2>${heading}</h2><p></p></section>`;
    }
    if (section.status === "failed") {
      return `${open} data-status="failed"><h2>${heading}</h2><p></p></section>`;
    }
    if (useGenerated[section.key]) {
      return `${open} data-status="filled"><h2>${heading}</h2>${section.html || "<p></p>"}</section>`;
    }
    // Keep the user's typed body when there is one; an empty section takes its
    // generated draft (the default "Keep mine" only guards text the user wrote).
    const existing = existingByKey.get(section.key);
    const typed = existing ? sectionBody(existing) : "";
    const hasText = typed.replace(/<[^>]*>/g, "").trim() !== "";
    const body = hasText ? typed : section.html || "<p></p>";
    return `${open} data-status="filled"><h2>${heading}</h2>${body}</section>`;
  };

  // Rebuild the document: free text first, then each section in template order.
  const merged: string[] = [];
  const free = freeText.join("").trim();
  if (free) merged.push(free);

  for (const section of run.sections) {
    seen.add(section.key);
    merged.push(renderSection(section));
  }

  // Any existing section not in this run (e.g. from an earlier template) is kept.
  for (const [key, part] of existingByKey) {
    if (seen.has(key)) continue;
    merged.push(part);
  }

  return merged.join("");
}

/**
 * Replace one section of a finished run in the editor's current HTML, leaving
 * every other section and the free text untouched. Used by the in-document
 * "Regenerate" button: Accept on a single-section reopen writes only that
 * section back.
 */
export function mergeGeneratedSection(
  currentHtml: string,
  run: TGenerationRun,
  templateId: string,
  sectionKey: string,
  useGenerated: Record<string, boolean>,
  discarded: Record<string, boolean>
): string {
  const section = run.sections.find((candidate) => candidate.key === sectionKey);
  if (!section) return currentHtml;

  const heading = escapeHtml(section.heading);
  const id = escapeAttr(section.key);
  const open = `<section data-template-section="true" data-template-id="${escapeAttr(templateId)}" data-section-id="${id}"`;
  let replacement: string;
  if (discarded[section.key]) {
    replacement = `${open} data-status="empty"><h2>${heading}</h2><p></p></section>`;
  } else if (section.status === "failed") {
    replacement = `${open} data-status="failed"><h2>${heading}</h2><p></p></section>`;
  } else if (useGenerated[section.key]) {
    replacement = `${open} data-status="filled"><h2>${heading}</h2>${section.html || "<p></p>"}</section>`;
  } else {
    replacement = `${open} data-status="filled"><h2>${heading}</h2>${section.html || "<p></p>"}</section>`;
  }

  // Replace only the matching section node; leave everything else as it is.
  const sectionRe = new RegExp(
    `<section\\b[^>]*data-template-section[^>]*data-section-id="${id.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}"[^>]*>[\\s\\S]*?<\\/section>`,
    "i"
  );
  if (!sectionRe.test(currentHtml)) {
    // The section is not in the document yet (e.g. it was never applied): append it.
    return `${currentHtml}${replacement}`;
  }
  return currentHtml.replace(sectionRe, replacement);
}
