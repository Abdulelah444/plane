/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

/**
 * Data blocks: structured content that lives *inside* a rich-text document.
 *
 * A block is one ProseMirror node whose `data` attribute holds JSON. A node view
 * draws it; a plain HTML serialisation of the same data is what reaches the API,
 * search, exports and the Copilot. The model never writes the HTML: our renderer
 * turns validated JSON into nodes, and the block's own atom is what is stored.
 *
 * Two invariants keep documents safe:
 *  1. The atom is atomic (`atom: true`, no editable content), so a collaborative
 *     merge can never half-apply one person's block edit over another's.
 *  2. Serialising to HTML always produces ordinary HTML (headings, tables,
 *     lists), so a reader that does not know about blocks still gets the data.
 */

export const DATA_BLOCK_TYPES = [
  "cards",
  "dataTable",
  "coverage",
  "relations",
  "openQuestions",
  "checks",
  "htmlBlock",
] as const;

export type TDataBlockType = (typeof DATA_BLOCK_TYPES)[number];

/** One open question raised anywhere in a document. */
export type TOpenMarker = { question: string; section?: string };

/**
 * A flag: a pointer for a person to judge. Not a test result — it has no pass or
 * fail, it never blocks or changes anything, and only a person dismisses it.
 */
export type TCheckProblem = {
  rule?: string;
  kind?: string;
  message: string;
  section?: string;
  /** The value the flag is about, e.g. a request id. */
  value?: string;
  blockId?: string;
};

/** A rule that could not be run, with its text and the reason. */
export type TUncheckedRule = { rule?: string; section?: string; text?: string; reason: string };

/** A dismissal, kept so it can be shown and undone. */
export type TDismissedFlag = {
  rule: string;
  value: string;
  section?: string;
  message?: string;
  reason: string;
  dismissed_by?: string;
  dismissed_at?: string;
};

export type TFlagsPayload = {
  problems: TCheckProblem[];
  /** Shown so the panel never implies everything was looked at. */
  unchecked?: TUncheckedRule[];
  dismissed?: TDismissedFlag[];
};

/* --------------------------------------------------------------------- */
/* Payloads                                                              */
/* --------------------------------------------------------------------- */

export type TCardField = {
  /** Stable key used by refs, e.g. "refused_when". */
  key: string;
  label: string;
  value: string | string[];
  /** "text" (default), "list" (bullets/chips) or "table". */
  kind?: "text" | "list" | "table";
  /** Shown in red: a refusal or other blocking condition. */
  tone?: "default" | "refusal";
  rows?: { cells: string[] }[];
};

export type TCard = {
  /** Code-assigned id, e.g. R1. Never written by the model. */
  id: string;
  title: string;
  fields: TCardField[];
};

export type TDataTableColumn = {
  key: string;
  label: string;
  /** Another section's key + field, e.g. "requests.id". */
  ref?: string;
};

export type TDataTableRow = {
  id?: string;
  cells: (string | string[] | TOpenMarker)[];
};

export type TCoverageGap = { row: string; column: string };
export type TCoveragePayload = {
  rowsLabel: string;
  columnsLabel: string;
  rows: string[];
  columns: string[];
  /** Filled cells as "rowIndex:columnIndex". */
  filled: string[];
  gaps: TCoverageGap[];
};

export type TRelationNode = { id: string; label: string };
export type TRelationEdge = { from: string; to: string; label?: string };

/* --------------------------------------------------------------------- */
/* Block data union                                                      */
/* --------------------------------------------------------------------- */

export type TCardsData = { kind: "cards"; title?: string; cards: TCard[] };

export type TDataTableData = {
  kind: "dataTable";
  title?: string;
  columns: TDataTableColumn[];
  rows: TDataTableRow[];
  rowIdPrefix?: string;
  /** Marks this table as a task list ("create work items from rows"). */
  role?: "tasks";
};

export type TDataBlockData =
  | TCardsData
  | TDataTableData
  | ({ kind: "coverage" } & TCoveragePayload)
  | ({ kind: "relations" } & { nodes: TRelationNode[]; edges: TRelationEdge[] })
  | ({ kind: "openQuestions" } & { items: TOpenMarker[] })
  | ({ kind: "checks" } & TFlagsPayload)
  | THtmlBlockData;

/**
 * HTML the model or a person wrote, shown only inside the sandboxed iframe.
 *
 * `caption` / `title` are the only part of the block a reader outside the editor
 * can be told about: the source itself is never handed to a reader (see
 * `htmlBlockFallbackText`).
 */
export type THtmlBlockData = {
  kind: "htmlBlock";
  html: string;
  sourceVisible?: boolean;
  caption?: string;
  title?: string;
};

export const isDataBlockData = (value: unknown): value is TDataBlockData =>
  typeof value === "object" && value !== null && "kind" in value;

/* --------------------------------------------------------------------- */
/* Plain-HTML fallback                                                   */
/* --------------------------------------------------------------------- */

const escapeText = (value: string): string => value.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

const escapeAttr = (value: string): string => escapeText(value).replace(/"/g, "&quot;");

const cellText = (value: string | string[] | TOpenMarker): string => {
  if (Array.isArray(value)) return value.join("; ");
  if (typeof value === "object" && value !== null) return `OPEN: ${value.question}`;
  return String(value ?? "");
};

const rowsTable = (columns: string[], rows: string[][], rowIds?: string[]): string => {
  const head = "<tr>" + columns.map((label) => `<th>${escapeText(label)}</th>`).join("") + "</tr>";
  const body = rows
    .map((row, index) => {
      const rowIdAttr = rowIds?.[index] ? ` data-row-id="${escapeAttr(rowIds[index]!)}"` : "";
      return `<tr${rowIdAttr}>` + row.map((cell) => `<td>${escapeText(cell)}</td>`).join("") + "</tr>";
    })
    .join("");
  return `<table><thead>${head}</thead><tbody>${body}</tbody></table>`;
};

/**
 * What a reader who is not looking at the editor is told about an HTML block:
 * its caption, else its title, else nothing at all. The block's source is never
 * returned — a plain-HTML reader would either show it as a wall of markup or
 * (on the server) risk emitting it as live markup.
 */
export const htmlBlockFallbackText = (data: THtmlBlockData): string => {
  const label = typeof data.caption === "string" ? data.caption : typeof data.title === "string" ? data.title : "";
  return label.trim();
};

/**
 * Render a block's data as ordinary HTML. This is what an API reader, an export,
 * the Copilot and a text search see — never the block node's own markup.
 */
export const dataBlockToHtml = (data: TDataBlockData): string => {
  switch (data.kind) {
    case "cards": {
      const out = data.cards
        .map((card) => {
          const fields = card.fields
            .map((field) => {
              const value = Array.isArray(field.value) ? field.value.join("; ") : String(field.value ?? "");
              const fieldKey = field.key ? ` data-field-key="${escapeAttr(field.key)}"` : "";
              return `<tr${fieldKey}><th>${escapeText(field.label)}</th><td>${escapeText(value)}</td></tr>`;
            })
            .join("");
          const cardId = card.id ? ` data-card-id="${escapeAttr(card.id)}"` : "";
          return `<h3${cardId}>${escapeText(card.id)}. ${escapeText(card.title)}</h3><table><tbody>${fields}</tbody></table>`;
        })
        .join("");
      return out || "<p></p>";
    }

    case "dataTable": {
      const columns = data.columns.map((column) => column.label);
      if (data.rowIdPrefix) columns.unshift("#");
      const rows = data.rows.map((row) => {
        const cells = row.cells.map(cellText);
        if (data.rowIdPrefix) cells.unshift(row.id ?? "");
        return cells;
      });
      // The row id is a stable anchor target, emitted as an attribute on the
      // row; the "#" cell holds the same id as readable text.
      const rowIds = data.rowIdPrefix ? data.rows.map((row) => row.id ?? "") : undefined;
      return rowsTable(columns, rows, rowIds);
    }

    case "coverage": {
      const head = [data.rowsLabel, ...data.columns];
      const rows = data.rows.map((rowLabel, rowIndex) => [
        rowLabel,
        ...data.columns.map((_, columnIndex) => (data.filled.includes(`${rowIndex}:${columnIndex}`) ? "yes" : "GAP")),
      ]);
      return rowsTable(head, rows);
    }

    case "relations": {
      const labelOf = (id: string) => data.nodes.find((node) => node.id === id)?.label ?? id;
      const rows = data.edges.map((edge) => [labelOf(edge.from), labelOf(edge.to), edge.label ?? ""]);
      return rowsTable(["From", "To", "How"], rows);
    }

    case "openQuestions": {
      if (data.items.length === 0) return "<p>None.</p>";
      const rows = data.items.map((item, index) => [String(index + 1), item.question, item.section ?? ""]);
      return rowsTable(["#", "Question", "Section"], rows);
    }

    case "checks": {
      if (data.problems.length === 0) return "<p>All checks pass.</p>";
      const items = data.problems
        .map(
          (problem) =>
            `<li>${escapeText(problem.section ? `${problem.section}: ${problem.message}` : problem.message)}</li>`
        )
        .join("");
      return `<ul>${items}</ul>`;
    }

    case "htmlBlock": {
      // The block's whole point is showing HTML, so the stored source is only
      // ever rendered inside the sandboxed iframe. Every reader outside it — an
      // export, search, the Copilot re-reading its own work, a notification —
      // gets the block's caption/title, never the source. With no caption there
      // is nothing worth saying, so the fallback is empty rather than a
      // paragraph of escaped markup.
      const label = htmlBlockFallbackText(data);
      return label ? `<p>${escapeText(label)}</p>` : "";
    }

    default:
      return "<p></p>";
  }
};

/** A short, human title for the block (used in menus and the read-only view). */
export const dataBlockTitle = (data: TDataBlockData): string => {
  switch (data.kind) {
    case "cards":
      return data.title || "Cards";
    case "dataTable":
      return data.title || (data.role === "tasks" ? "Tasks" : "Table");
    case "coverage":
      return "Coverage";
    case "relations":
      return "Relations";
    case "openQuestions":
      return "Open questions";
    case "checks":
      return "Checks";
    case "htmlBlock":
      return "HTML";
    default:
      return "Block";
  }
};

/** Stable id for a block instance (used by the Checks strip to link to it). */
export const newBlockId = (): string =>
  `blk-${Math.random().toString(36).slice(2, 10)}${Date.now().toString(36).slice(-4)}`;

/** A freshly inserted block starts empty but editable. */
export const emptyBlockData = (kind: TDataBlockType): TDataBlockData => {
  switch (kind) {
    case "cards":
      return { kind: "cards", cards: [] };
    case "dataTable":
      return {
        kind: "dataTable",
        columns: [
          { key: "a", label: "Column A" },
          { key: "b", label: "Column B" },
        ],
        rows: [],
      };
    case "coverage":
      return {
        kind: "coverage",
        rowsLabel: "Rows",
        columnsLabel: "Columns",
        rows: [],
        columns: [],
        filled: [],
        gaps: [],
      };
    case "relations":
      return { kind: "relations", nodes: [], edges: [] };
    case "openQuestions":
      return { kind: "openQuestions", items: [] };
    case "checks":
      return { kind: "checks", problems: [] };
    case "htmlBlock":
      return { kind: "htmlBlock", html: "" };
    default:
      return { kind: "cards", cards: [] };
  }
};

export { escapeText as escapeBlockText, escapeAttr as escapeBlockAttr, cellText };
