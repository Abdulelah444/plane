/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

/**
 * Typed template-section blocks, shared by the settings format builder and the
 * JSON importer. This module is pure (no React, no fetching) so it can be unit
 * tested and reused on the server-shaped payloads directly.
 *
 * A template section carries `blocks`: an ordered list of block descriptors.
 * "Free text" is an empty list — the server then falls back to prose, so simple
 * templates need no setup at all.
 */

export type TBlockType =
  | "prose"
  | "list"
  | "checklist"
  | "table"
  | "cards"
  | "coverage"
  | "relations"
  | "open_items"
  | "checks"
  | "html"
  | "mermaid"
  | "chart";

export const BLOCK_TYPES: { type: TBlockType; label: string; description: string }[] = [
  { type: "prose", label: "Prose", description: "Paragraphs." },
  { type: "list", label: "List", description: "A bullet list." },
  { type: "checklist", label: "Checklist", description: "A task list with fixed items." },
  { type: "table", label: "Table", description: "A real table with a header row." },
  { type: "cards", label: "Cards", description: "One sub-block per item, with fields." },
  { type: "coverage", label: "Coverage grid", description: "Rows from one table against columns from another." },
  { type: "relations", label: "Relations diagram", description: "A node diagram drawn from a table naming modules." },
  { type: "open_items", label: "Open questions", description: "Built by code from every open marker." },
  { type: "checks", label: "Checks", description: "The template's checks, with links to problems." },
  { type: "html", label: "HTML", description: "Sandboxed HTML. Off unless you enable it." },
  { type: "mermaid", label: "Diagram", description: "A Mermaid diagram the model draws." },
  { type: "chart", label: "Chart", description: "A chart the model draws from the source." },
];

export type TBlockColumn = {
  key: string;
  label: string;
  /** Another section's `key` + one of its fields, e.g. "tests.name". */
  ref?: string;
};

export type TBlockField = {
  key: string;
  label: string;
  kind: "text" | "list" | "table";
  ref?: string;
  /** A table field's own columns. */
  columns?: TBlockColumn[];
};

export type TFormatBlock = {
  type: TBlockType;
  title?: string;
  /** prose */
  exact_lines?: number;
  max_lines?: number;
  /** list / checklist */
  min_items?: number;
  fixed_items?: string[];
  /** table */
  columns?: TBlockColumn[];
  min_rows?: number;
  fixed_first_rows?: Record<string, string>[];
  row_id_prefix?: string;
  /** cards */
  id_prefix?: string;
  title_label?: string;
  fields?: TBlockField[];
  /** coverage: which sibling block supplies rows and columns */
  source_block?: number;
  from_column?: string;
  to_column?: string;
  rows_label?: string;
  columns_label?: string;
  /** relations: which sibling table names other modules */
  needs_column?: string;
  gives_column?: string;
  what_column?: string;
  self?: string;
  /** html */
  enabled?: boolean;
  /** html / mermaid / chart: what the visual must show, in the author's words. */
  prompt?: string;
  /** a table that becomes a task list ("create work items from rows") */
  role?: "tasks";
};

/** A stable, file-safe slug: lowercase, words joined by "-". */
export const slugify = (value: string): string =>
  (value || "")
    .toLowerCase()
    .replace(/[^\w]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 60) || "section";

/**
 * Derive every section's `key` from its heading, de-duplicating with a numeric
 * suffix (tasks, tasks-2). Keys already present are kept as-is, so a stable key
 * never silently changes when a heading is edited.
 */
export const assignSectionKeys = <T extends { key?: string; heading: string }>(sections: T[]): T[] => {
  const seen = new Set<string>();
  return sections.map((section) => {
    const existing = (section.key || "").trim();
    if (existing && !seen.has(existing)) {
      seen.add(existing);
      return section;
    }
    const base = slugify(existing || section.heading);
    let key = base;
    let index = 2;
    while (seen.has(key)) {
      key = `${base}-${index}`;
      index += 1;
    }
    seen.add(key);
    return { ...section, key };
  });
};

export const defaultBlock = (type: TBlockType, _index: number): TFormatBlock => {
  switch (type) {
    case "prose":
      return { type };
    case "list":
      return { type };
    case "checklist":
      return { type, fixed_items: [] };
    case "table":
      return { type, columns: [{ key: "column-1", label: "" }] };
    case "cards":
      return {
        type,
        id_prefix: "C",
        title_label: "Name",
        fields: [{ key: "text", label: "", kind: "text" }],
      };
    case "coverage":
      return { type, from_column: "request", to_column: "name", rows_label: "Request", columns_label: "Test" };
    case "relations":
      return { type, needs_column: "from", gives_column: "to", what_column: "what" };
    case "open_items":
    case "checks":
      return { type };
    case "html":
      // Off unless the template turns it on.
      return { type, enabled: false };
    case "mermaid":
    case "chart":
      return { type };
    default:
      return { type: "prose" };
  }
};

/** A one-line human summary of a block, for the collapsed builder row. */
export const describeBlock = (block: TFormatBlock): string => {
  switch (block.type) {
    case "prose":
      return block.exact_lines
        ? `Prose · exactly ${block.exact_lines} line${block.exact_lines === 1 ? "" : "s"}`
        : "Prose";
    case "list":
      return block.min_items ? `List · at least ${block.min_items}` : "List";
    case "checklist": {
      const count = (block.fixed_items || []).filter(Boolean).length;
      return count ? `Checklist · ${count} fixed item${count === 1 ? "" : "s"}` : "Checklist";
    }
    case "table": {
      const columns = (block.columns || []).length;
      const rows = block.min_rows ? ` · at least ${block.min_rows} rows` : "";
      return `Table · ${columns} column${columns === 1 ? "" : "s"}${rows}`;
    }
    case "cards": {
      const fields = (block.fields || []).length;
      return `Cards · ${fields} field${fields === 1 ? "" : "s"}`;
    }
    case "coverage":
      return `Coverage · ${block.rows_label || "Rows"} × ${block.columns_label || "Columns"}`;
    case "relations":
      return `Relations · from column "${block.needs_column || "from"}"`;
    case "open_items":
      return "Open questions · collected by code";
    case "checks":
      return "Checks · collected by code";
    case "html":
      return block.enabled ? "HTML · enabled" : "HTML · off";
    case "mermaid":
      return "Diagram · Mermaid";
    case "chart":
      return "Chart";
    default:
      return String(block.type);
  }
};

export const blockNeedsRefSection = (block: TFormatBlock): boolean =>
  (block.columns || []).some((column) => Boolean(column.ref)) ||
  (block.fields || []).some((field) => Boolean(field.ref));

/* ------------------------------------------------------------------------- */
/* JSON template files: import with line-level errors, export               */
/* ------------------------------------------------------------------------- */

export type TTemplateFile = {
  name: string;
  kind: "task" | "page";
  description?: string;
  rules?: string;
  sections: TProjectTemplateFileSection[];
};

/**
 * A structured rule on a template section. Running one produces FLAGS for a
 * person to judge; it never passes, fails, blocks or auto-fixes anything.
 */
export type TTemplateRule = {
  id?: string;
  kind: "covered_by" | "has_at_least_one" | "appears_exactly_once" | "unknown";
  from?: string;
  field?: string;
  to?: string;
  target_field?: string;
  link_field?: string;
  kind_field?: string;
  kind_value?: string;
  /** The rule in words, kept so a flag's reason reads plainly. */
  label?: string;
};

export type TProjectTemplateFileSection = {
  key?: string;
  heading: string;
  placeholder?: string;
  prompt?: string;
  blocks?: TFormatBlock[];
  source?: "generated" | "collected";
  collector?: string;
  /** The old prose rules. Kept so an older export still imports. */
  coverage?: string[];
  /** Structured rules: the working form. */
  rules?: TTemplateRule[];
};

export type TImportError = {
  /** 1-based line in the pasted file, or null when the problem is the whole file. */
  line: number | null;
  path: string;
  message: string;
};

export type TImportResult = { ok: true; template: TTemplateFile } | { ok: false; errors: TImportError[] };

/**
 * Find the 1-based line of `"<key>": "<value>"` inside the raw text, so an error
 * can point at the offending line rather than the whole file. Falls back to the
 * line of the first occurrence of the key, then to 1.
 */
export const findLine = (raw: string, key: string, value?: string): number => {
  const lines = raw.split("\n");
  const keyPattern = `"${key}"`;
  for (let i = 0; i < lines.length; i += 1) {
    if (!lines[i].includes(keyPattern)) continue;
    if (value === undefined) return i + 1;
    // The value may continue onto following lines; scan a small window.
    const window = lines.slice(i, Math.min(i + 12, lines.length)).join("\n");
    if (window.includes(JSON.stringify(value).slice(1, -1))) return i + 1;
  }
  return 1;
};

const isPlainObject = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

const asString = (value: unknown): string => (typeof value === "string" ? value : "");

/**
 * Validate and normalise a template JSON file. Every problem is reported with
 * the line it came from; nothing is applied unless the whole file is valid.
 */
export const parseTemplateFile = (raw: string): TImportResult => {
  if (!raw.trim()) {
    return { ok: false, errors: [{ line: null, path: "", message: "The file is empty." }] };
  }

  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch (error) {
    const message = error instanceof Error ? error.message : "Invalid JSON.";
    // V8 reports "... at position 123"; turn it into a line number.
    const position = Number(/position (\d+)/.exec(message)?.[1] ?? NaN);
    const line = Number.isNaN(position) ? null : raw.slice(0, position).split("\n").length;
    return { ok: false, errors: [{ line, path: "", message: `Invalid JSON: ${message}` }] };
  }

  const errors: TImportError[] = [];
  const fail = (key: string, path: string, message: string, value?: string) =>
    errors.push({ line: findLine(raw, key, value), path, message });

  if (!isPlainObject(parsed)) {
    return { ok: false, errors: [{ line: 1, path: "", message: "A template file must be a JSON object." }] };
  }

  const name = asString(parsed.name).trim();
  if (!name) fail("name", "name", "A template needs a name.");

  const kind = parsed.kind === undefined ? "task" : asString(parsed.kind);
  if (kind !== "task" && kind !== "page") fail("kind", "kind", 'kind must be "task" or "page".');

  const rawSections = parsed.sections;
  if (!Array.isArray(rawSections) || rawSections.length === 0) {
    fail("sections", "sections", "A template needs at least one section.");
  }

  const headings = new Set<string>();
  const keys = new Set<string>();
  const sections: TProjectTemplateFileSection[] = [];

  (Array.isArray(rawSections) ? rawSections : []).forEach((entry, index) => {
    const path = `sections[${index}]`;
    if (!isPlainObject(entry)) {
      errors.push({ line: findLine(raw, "sections"), path, message: "Each section must be an object." });
      return;
    }

    const heading = asString(entry.heading).trim();
    if (!heading) {
      errors.push({ line: findLine(raw, "heading"), path: `${path}.heading`, message: "A section needs a heading." });
    } else if (headings.has(heading)) {
      errors.push({
        line: findLine(raw, "heading", heading),
        path: `${path}.heading`,
        message: `Duplicate heading "${heading}" — headings must be unique.`,
      });
    } else {
      headings.add(heading);
    }

    const key = asString(entry.key).trim();
    if (key) {
      if (keys.has(key)) {
        errors.push({
          line: findLine(raw, "key", key),
          path: `${path}.key`,
          message: `Duplicate section key "${key}".`,
        });
      }
      keys.add(key);
    }

    const placeholder = asString(entry.placeholder);
    if (placeholder.length > 140) {
      errors.push({
        line: findLine(raw, "placeholder", placeholder.slice(0, 40)),
        path: `${path}.placeholder`,
        message: `Placeholder is ${placeholder.length} characters; the limit is 140.`,
      });
    }

    const source = entry.source === "collected" ? "collected" : "generated";
    const blocks = validateBlocks(entry.blocks, raw, path, errors);

    sections.push({
      key: key || undefined,
      heading,
      placeholder,
      prompt: asString(entry.prompt),
      blocks,
      source,
      collector: asString(entry.collector),
      coverage: Array.isArray(entry.coverage) ? entry.coverage.map((rule) => String(rule)) : [],
      rules: parseRules(entry.rules, entry.coverage),
    });
  });

  if (errors.length > 0) return { ok: false, errors };

  return {
    ok: true,
    template: {
      name,
      kind: kind as "task" | "page",
      description: asString(parsed.description),
      rules: asString(parsed.rules),
      sections: assignSectionKeys(sections),
    },
  };
};

/**
 * A section's rules from a file.
 *
 * Structured `rules` are used as they are. A file that only carries the old
 * prose `coverage` has it translated, so an older export still gains working
 * flags instead of silently losing them.
 */
const parseRules = (rawRules: unknown, rawCoverage: unknown): TTemplateRule[] => {
  if (Array.isArray(rawRules) && rawRules.length > 0) {
    return rawRules
      .filter((rule): rule is Record<string, unknown> => typeof rule === "object" && rule !== null)
      .map((rule) => {
        const parsed = rule as unknown as TTemplateRule;
        return Object.assign({}, parsed, { kind: asString(rule.kind) as TTemplateRule["kind"] });
      });
  }
  if (!Array.isArray(rawCoverage)) return [];
  return (
    rawCoverage
      .map((sentence) => asString(sentence).trim())
      .filter(Boolean)
      // Unknown prose becomes an "unknown" rule: reported as not checked rather
      // than pretended to be enforced.
      .map((sentence) => ({ kind: "unknown" as const, label: sentence }))
  );
};

const validateBlocks = (rawBlocks: unknown, raw: string, path: string, errors: TImportError[]): TFormatBlock[] => {
  if (rawBlocks === undefined || rawBlocks === null) return [];
  if (!Array.isArray(rawBlocks)) {
    errors.push({ line: findLine(raw, "blocks"), path: `${path}.blocks`, message: "blocks must be a list." });
    return [];
  }

  const blocks: TFormatBlock[] = [];
  rawBlocks.forEach((entry, index) => {
    const blockPath = `${path}.blocks[${index}]`;
    if (!isPlainObject(entry)) {
      errors.push({ line: findLine(raw, "blocks"), path: blockPath, message: "Each block must be an object." });
      return;
    }
    const type = asString(entry.type);
    const known = BLOCK_TYPES.find((candidate) => candidate.type === type);
    if (!known) {
      errors.push({
        line: findLine(raw, "type", type),
        path: `${blockPath}.type`,
        message: `Unknown block type "${type}". Use one of: ${BLOCK_TYPES.map((b) => b.type).join(", ")}.`,
      });
      return;
    }

    if (type === "table") {
      const columns = entry.columns;
      if (!Array.isArray(columns) || columns.length === 0) {
        errors.push({
          line: findLine(raw, "columns"),
          path: `${blockPath}.columns`,
          message: "A table needs columns.",
        });
        return;
      }
      const seen = new Set<string>();
      columns.forEach((column, columnIndex) => {
        const key = isPlainObject(column) ? asString(column.key).trim() : "";
        if (!key) {
          errors.push({
            line: findLine(raw, "columns"),
            path: `${blockPath}.columns[${columnIndex}].key`,
            message: "Each column needs a key.",
          });
        } else if (seen.has(key)) {
          errors.push({
            line: findLine(raw, "columns", key),
            path: `${blockPath}.columns[${columnIndex}].key`,
            message: `Column key "${key}" is used twice — keys must be unique within a table.`,
          });
        }
        seen.add(key);
      });
    }

    if (type === "cards") {
      const fields = entry.fields;
      if (!Array.isArray(fields) || fields.length === 0) {
        errors.push({ line: findLine(raw, "fields"), path: `${blockPath}.fields`, message: "Cards need fields." });
        return;
      }
      const seen = new Set<string>();
      fields.forEach((field, fieldIndex) => {
        const key = isPlainObject(field) ? asString(field.key).trim() : "";
        if (!key) {
          errors.push({
            line: findLine(raw, "fields"),
            path: `${blockPath}.fields[${fieldIndex}].key`,
            message: "Each card field needs a key.",
          });
        } else if (seen.has(key)) {
          errors.push({
            line: findLine(raw, "fields", key),
            path: `${blockPath}.fields[${fieldIndex}].key`,
            message: `Card field key "${key}" is used twice — keys must be unique within a block.`,
          });
        }
        seen.add(key);
      });
    }

    blocks.push(entry as TFormatBlock);
  });

  return blocks;
};

/** Serialise a template as the JSON file format, ready to download. */
export const templateToFile = (template: {
  name: string;
  kind: "task" | "page";
  description?: string;
  rules?: string;
  sections: TProjectTemplateFileSection[];
}): string => {
  const file: TTemplateFile = {
    name: template.name,
    kind: template.kind,
    ...(template.description ? { description: template.description } : {}),
    ...(template.rules ? { rules: template.rules } : {}),
    sections: template.sections.map((section) => {
      const entry: TProjectTemplateFileSection = { key: section.key, heading: section.heading };
      if (section.placeholder) entry.placeholder = section.placeholder;
      if (section.prompt) entry.prompt = section.prompt;
      if (section.blocks && section.blocks.length > 0) entry.blocks = section.blocks;
      if (section.source === "collected") {
        entry.source = "collected";
        if (section.collector) entry.collector = section.collector;
      }
      if (section.rules && section.rules.length > 0) entry.rules = section.rules;
      return entry;
    }),
  };
  return JSON.stringify(file, null, 2);
};

/** A filename-safe slug for the download. */
export const templateFileName = (name: string): string => `${slugify(name) || "template"}.json`;

/**
 * A readable message from a server error body, whatever shape it came in.
 *
 * The API returns ``{"error": "..."}`` for a plain failure and a field-keyed
 * object (``{"name": ["..."]}``, ``{"sections": [...]}``) for validation, so a
 * screen that only reads ``error`` shows nothing useful. This flattens both.
 */
export const errorMessage = (caught: unknown, fallback: string): string => {
  if (typeof caught !== "object" || caught === null) return fallback;
  const body = caught as Record<string, unknown>;
  if (typeof body.error === "string" && body.error) return body.error;
  const parts: string[] = [];
  for (const value of Object.values(body)) {
    if (typeof value === "string" && value) parts.push(value);
    else if (Array.isArray(value)) {
      for (const item of value) {
        if (typeof item === "string" && item) parts.push(item);
        else if (typeof item === "object" && item !== null) {
          const nested = errorMessage(item, "");
          if (nested) parts.push(nested);
        }
      }
    }
  }
  return parts.join(" ") || fallback;
};
