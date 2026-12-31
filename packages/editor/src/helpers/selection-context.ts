/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

/*
 * What the AI dropdown knows about the selection besides the words themselves.
 *
 * The dropdown suggests what to *do* with a selection, and the useful action
 * depends on where the text sits, not only on what it says. This module reads
 * that situation out of the rendered editor: the text's kind, the paragraph or
 * table row and its column headers, the templated section and block it lives in,
 * the card and field, open markers, flags and comment threads on or near it, the
 * document's outline. Every read is best-effort against real DOM, so a rendered
 * node view that changes its markup degrades to "unknown" instead of throwing.
 *
 * Two things stay out of here: the host app's facts (the document's type, title
 * and the work item's state) and the host's handlers — the app supplies those.
 */

import type { Editor } from "@tiptap/react";
import type { ResolvedPos } from "@tiptap/pm/model";
// local imports
import type { TSelectionTextKind } from "@/helpers/selection-suggestions";
import { CORE_EXTENSIONS } from "@/constants/extension";
import { BLOCK_DATA_ATTR, parseBlockData } from "@/extensions/data-block/extension";
import { cellText, isOpenMarkerText } from "@/extensions/data-block/types";

/** The attribute the template renderer puts on an open marker's inline node. */
const OPEN_MARKER_ATTRIBUTE = "data-open";

/** Everything the prompt is told about the selection, as plain data. */
export type TSelectionContext = {
  /** What kind of text the selection is. */
  text_kind: TSelectionTextKind;
  /** The enclosing section's heading, when the selection sits in a section. */
  section_heading?: string;
  /** The template section's key (a stable name such as `requests`), when known. */
  section_key?: string;
  /** The data block's kind (`cards`, `dataTable`, …), when inside one. */
  block_type?: string;
  /** The table column's header, when the selection is in a table cell. */
  column_label?: string;
  /** The table row's id or first cell, when the selection is in a table row. */
  row_label?: string;
  /** The card's field label, when the selection is inside a card field. */
  card_field?: string;
  /** The card's id and title, when the selection is inside a card. */
  card_label?: string;
  /** The paragraph or block around the selection, for the prompt's context. */
  near_text?: string;
  /** The document's headings, in order. */
  outline: string[];
  /** Open questions on or near the selection. */
  open_markers: string[];
  /** Whether the selected text itself contains an open marker. */
  selection_has_open: boolean;
  /** Flags (checks that did not pass) on or near the selection. */
  flags: string[];
  /** Open comment threads on or near the selection, with their quoted text. */
  comment_threads: string[];
  /** A one-line description of the selection's shape (a sentence, a few words, …). */
  selection_shape: string;
};

/** How much surrounding text the prompt gets on each side. */
const NEAR_TEXT_LIMIT = 600;
/** How many comment threads still count as "on or near" the selection. */
const NEAR_MARKERS = 3;

/** The text of an element, as a reader sees it, collapsed to one line. */
const elementText = (element: Element | null | undefined): string =>
  (element?.textContent ?? "").replace(/\s+/g, " ").trim();

/**
 * The individual words of the selection, as DOM text nodes, and the closest
 * inline run around each. Used to answer "what is under the selection": a table
 * cell (with its column header), a card field, a node view's own element.
 */
const selectedWords = (editor: Editor): Range | null => {
  const { from, to } = editor.state.selection;
  if (from === to) return null;
  try {
    const start = editor.view.domAtPos(from, 1).node;
    const end = editor.view.domAtPos(to, -1).node;
    const range = editor.view.dom.ownerDocument.createRange();
    range.setStart(start, start.nodeType === Node.TEXT_NODE ? Math.min(1, start.textContent?.length ?? 0) : 0);
    range.setEnd(end, end.nodeType === Node.TEXT_NODE ? (end.textContent?.length ?? 0) : end.childNodes.length);
    // A range built across two places must actually be inside the editor: after the editor
    // has re-rendered (a mounted node view), `domAtPos` can point at stale text nodes.
    if (!editor.view.dom.contains(range.startContainer) || !editor.view.dom.contains(range.endContainer)) return null;
    if (!range.toString().trim()) return null;
    return range;
  } catch {
    return null;
  }
};

/** The closest ancestor matching `selector`, from a range's start, within the editor. */
const closestFromRange = (editor: Editor, range: Range | null, selector: string): HTMLElement | null => {
  if (!range) return null;
  let node: Node | null = range.startContainer;
  if (node.nodeType === Node.TEXT_NODE) node = node.parentElement;
  let element = node as HTMLElement | null;
  while (element && element !== editor.view.dom) {
    if (element.matches?.(selector)) return element;
    element = element.parentElement;
  }
  return null;
};

/** The cell of a rendered data table (or a plain HTML table) under a range. */
const cellFromRange = (editor: Editor, range: Range | null): HTMLTableCellElement | null => {
  const cell = closestFromRange(editor, range, "td, th");
  return (cell as HTMLTableCellElement | null) ?? null;
};

/** The cell in the same column, in the header row: the column's name. */
const columnLabelFor = (cell: HTMLTableCellElement | null): string | undefined => {
  if (!cell) return undefined;
  const table = cell.closest("table");
  if (!table) return undefined;
  const headerRow = table.querySelector("thead tr") ?? table.querySelector("tr");
  if (!headerRow || headerRow === cell.parentElement) return undefined;
  const index = Array.from(cell.parentElement?.children ?? []).indexOf(cell);
  const header = Array.from(headerRow.children)[index] as HTMLElement | undefined;
  return elementText(header) || undefined;
};

/** The row's identity: its id cell (T2, R3) or, failing that, its first cell. */
const rowLabelFor = (cell: HTMLTableCellElement | null): string | undefined => {
  const row = cell?.parentElement;
  if (!row) return undefined;
  const first = row.querySelector("td, th") as HTMLElement | null;
  return elementText(first) || undefined;
};

/** `R3 · Refused when`: the card a field belongs to, named the way a reader sees it. */
const cardLabelFor = (card: HTMLElement | null): string | undefined => {
  if (!card) return undefined;
  const id = elementText(card.querySelector("[class*='font-mono']"));
  const title = elementText(card.querySelector("[class*='truncate']"));
  const label = [id, title].filter(Boolean).join(" · ");
  return label || undefined;
};

/** The field's own caption (`<dt>`), which is how a card field is named. */
const fieldLabelFor = (field: HTMLElement | null): string | undefined => {
  if (!field) return undefined;
  const caption = field.querySelector("dt");
  return elementText(caption) || undefined;
};

/** The names a node and its ancestors carry, innermost first. */
const ancestorNodeNames = (editor: Editor): string[] => {
  const { $from } = editor.state.selection;
  const names: string[] = [];
  for (let depth = $from.depth; depth >= 0; depth -= 1) names.push($from.node(depth).type.name);
  return names;
};

/** The text kind, from the block the selection resolves to and the words themselves. */
export const inferTextKind = (
  editor: Editor,
  selection: string,
  cell?: HTMLTableCellElement | null
): TSelectionTextKind => {
  const names = ancestorNodeNames(editor);
  const name = editor.state.selection.$from.parent.type.name;
  if (name === CORE_EXTENSIONS.CODE_BLOCK || names.includes(CORE_EXTENSIONS.CODE_BLOCK)) return "code";

  const range = selectedWords(editor);
  if (closestFromRange(editor, range, "pre, code")) return "code";
  // A data-table cell that is not a task list is a table cell; a task row is one row per task.
  const isTaskList = names.includes("taskList") || names.includes("taskItem");
  if (cell || names.includes("tableCell") || names.includes("tableHeader")) {
    const blockType = closestFromRange(editor, range, "[data-block-kind]")?.getAttribute("data-block-kind");
    return blockType === "dataTable" && isTaskList ? "task_row" : "table_cell";
  }
  if (closestFromRange(editor, range, "[data-card-id]")) return "table_cell";

  // The plain-text shape of the words decides the rest.
  const trimmed = selection.trim();
  if (/^[\w.-]+(\s*>\s*[\w.-]+)+\s*$/.test(trimmed) || /^[\w.-]+\s*(→|->)\s*[\w.-]+$/.test(trimmed)) {
    // `requests > create`: a path or case name, which reads as a test name.
    return "test_name";
  }
  if (/^[\w./-]+\.(test|spec)\.[tj]sx?$/.test(trimmed) || /^(it|test|describe)\s*\(/.test(trimmed)) {
    return "test_name";
  }
  if (/^- |^\d+\. |^\[[ x]\] /.test(trimmed) || trimmed.includes("\n- ")) return "list";
  if (["listItem", "taskItem", "bulletList", "orderedList", "taskList"].some((node) => names.includes(node))) {
    return "list";
  }
  return "prose";
};

/** One line describing what kind of selection this is, for the prompt and the UI. */
export const describeSelectionShape = (selection: string): string => {
  const words = selection.trim().split(/\s+/).filter(Boolean).length;
  if (selection.includes("\n")) return "several lines";
  if (words <= 3) return `a few words (${words})`;
  if (words <= 18) return `a sentence (${words} words)`;
  return `a passage (${words} words)`;
};

/** The document's outline: every heading, in order. */
export const selectionOutline = (editor: Editor): string[] => {
  const headings: string[] = [];
  editor.state.doc.descendants((node) => {
    if (node.type.name === "heading") {
      const text = node.textContent.replace(/\s+/g, " ").trim();
      if (text) headings.push(text);
    }
    return true;
  });
  return headings;
};

/**
 * The data block the selection sits in.
 *
 * A block is an atom with no text, so a selection *inside* it is rare: the person
 * more often selects the paragraph right beside it, or the block's rendered text
 * (which the node view draws). So the search starts at the selected node and walks
 * outward — the block itself, then the parent, then a block whose rendered element
 * contains the selection.
 */
const dataBlockAt = (editor: Editor): { kind: string; data: unknown; blockId: string } | null => {
  const { $from } = editor.state.selection;
  for (let depth = $from.depth; depth >= 0; depth -= 1) {
    const node = $from.node(depth);
    if (node.type.name !== "dataBlock") continue;
    return {
      kind: String(node.attrs.kind ?? ""),
      data: blockDataOf(node.attrs),
      blockId: String(node.attrs.blockId ?? ""),
    };
  }
  // Next: the rendered block around the selection (a node view's own text).
  const range = selectedWords(editor);
  const rendered = closestFromRange(editor, range, "[data-block-id]");
  const renderedId = rendered?.getAttribute("data-block-id");
  if (renderedId) return blockById(editor, renderedId);
  // Last: the nearest block node in document order, if the selection is right beside it.
  let nearest: { kind: string; data: unknown; blockId: string } | null = null;
  let nearestDistance = Number.POSITIVE_INFINITY;
  // The block-parent depth is computed once: a full-document selection (Ctrl+A) resolves
  // to the document root, whose parent is not a textblock, so `depthOfBlockParent` would
  // return -1 and `$from.start(-1)` throws. Fall back to the selection's own range then.
  const blockDepth = depthOfBlockParent($from);
  const from = blockDepth >= 0 ? $from.start(blockDepth) : $from.pos;
  const to = blockDepth >= 0 ? $from.end(blockDepth) : $from.pos;
  editor.state.doc.descendants((node, pos) => {
    if (node.type.name !== "dataBlock") return true;
    // The block's outer edges: `pos - 1` is just before its opening token and
    // `pos + node.nodeSize` just after its closing token.
    const distance = Math.min(Math.abs(pos - 1 - to), Math.abs(pos + node.nodeSize - from));
    if (distance < nearestDistance) {
      nearestDistance = distance;
      nearest = {
        kind: String(node.attrs.kind ?? ""),
        data: blockDataOf(node.attrs),
        blockId: String(node.attrs.blockId ?? ""),
      };
    }
    return true;
  });
  // The block right beside the selected block counts as "on" it; a block elsewhere does not.
  return nearestDistance === 0 ? nearest : null;
};

/**
 * A block node's data, however it arrived: the attribute holds JSON text from a saved
 * document, but the editor parses it into an object when the block is inserted at
 * runtime (a node view's own update), so both shapes occur.
 */
const blockDataOf = (attrs: Record<string, unknown>): unknown => {
  const raw = attrs.data ?? attrs[BLOCK_DATA_ATTR];
  return parseBlockData(raw) ?? (typeof raw === "object" ? raw : null);
};

/**
 * Whether the selection sits inside an open marker, however the renderer wrote it: a
 * `data-open` node, or the "OPEN" chip whose question follows it as plain text.
 */
const isOpenMarkerAt = (editor: Editor, range: Range | null, selection: string): boolean => {
  // The block the selection is in, and whether an "OPEN" chip precedes it there.
  const paragraph = closestFromRange(editor, range, "p, li, blockquote, td, h1, h2, h3, h4, h5, h6");
  if (!paragraph) return false;
  // The selection's words, as given: the DOM range may start a word early, but the text
  // the person selected is what the question must precede.
  const selected = selection.replace(/\s+/g, " ").trim();
  const text = elementText(paragraph);
  const at = selected ? text.indexOf(selected.slice(0, 40)) : -1;
  if (at < 0) return false;
  // The nearest "OPEN" before the selection, with no sentence after it: the chip and its
  // question are one item, and a later sentence in the same paragraph is not.
  const before = text.slice(0, at);
  const chip = before.lastIndexOf("OPEN");
  return chip >= 0 && !/[.!?]/.test(before.slice(chip + "OPEN".length)) && selection.trim().length > 0;
};

/** The depth of the node the selection's text lives in (a paragraph, a list item, …). */
const depthOfBlockParent = ($from: ResolvedPos): number => ($from.parent.isTextblock ? $from.depth : $from.depth - 1);

const blockById = (editor: Editor, blockId: string) => {
  let found: { kind: string; data: unknown; blockId: string } | null = null;
  editor.state.doc.descendants((node) => {
    if (found || node.type.name !== "dataBlock") return true;
    if (String(node.attrs.blockId ?? "") !== blockId) return true;
    found = { kind: String(node.attrs.kind ?? ""), data: blockDataOf(node.attrs), blockId };
    return false;
  });
  return found;
};

/**
 * Open markers anywhere in the block the selection sits in — a data table's
 * `{question}` cells, a card's list of questions, an open-questions block.
 */
const openMarkersInBlock = (data: unknown): string[] => {
  const found: string[] = [];
  const walk = (node: unknown): void => {
    if (node === null || node === undefined || found.length > 24) return;
    if (Array.isArray(node)) {
      node.forEach(walk);
      return;
    }
    if (typeof node === "object") {
      const record = node as Record<string, unknown>;
      if (typeof record.question === "string" && record.question.trim()) {
        found.push(record.question.trim());
        return;
      }
      Object.values(record).forEach(walk);
      return;
    }
    if (typeof node === "string" && /\bOPEN:\s*\S/.test(node)) {
      found.push(node.replace(/^.*\bOPEN:\s*/, "").trim());
    }
  };
  walk(data);
  return found;
};

/** Flags (a checks block's problems) anywhere in the block the selection sits in. */
const flagsInBlock = (data: unknown): string[] => {
  const record = (data ?? {}) as { problems?: unknown };
  if (!Array.isArray(record.problems)) return [];
  return record.problems
    .map((problem) =>
      problem && typeof problem === "object" && "message" in problem
        ? String((problem as { message: unknown }).message)
        : ""
    )
    .filter(Boolean)
    .slice(0, 6);
};

/** Open comment threads on or near the selection, as `author?: quote` lines. */
const threadsNear = (editor: Editor, range: Range | null): string[] => {
  const marks = Array.from(editor.view.dom.querySelectorAll<HTMLElement>("mark[data-comment-thread-id]"));
  if (marks.length === 0) return [];
  // "Near" is judged in document order: the selected mark(s), plus one before and one after.
  let selected: HTMLElement[] = [];
  if (range) {
    selected = marks.filter((mark) => {
      try {
        return range.intersectsNode(mark);
      } catch {
        return false;
      }
    });
  }
  let chosen = selected;
  if (chosen.length === 0) {
    // No mark under the selection: take the ones closest to it, if any sit in the same block.
    const block = closestFromRange(editor, range, "[data-block-id], [data-section-id]") ?? editor.view.dom;
    chosen = marks.filter((mark) => block.contains(mark)).slice(0, NEAR_MARKERS);
  }
  return chosen
    .slice(0, 5)
    .map((mark) => elementText(mark))
    .filter(Boolean);
};

/** The paragraph (or block) the selection sits in, where nothing narrower exists. */
const nearTextFor = (editor: Editor, selection: string, range: Range | null): string | undefined => {
  const block =
    closestFromRange(editor, range, "[data-card-id], [data-block-id], blockquote, li, .data-block") ??
    closestFromRange(editor, range, "p, h1, h2, h3, h4, h5, h6, td") ??
    editor.view.dom;
  const text = elementText(block);
  if (!text) return undefined;
  const at = text.indexOf(selection.trim().slice(0, 60));
  if (at < 0) return text.slice(0, NEAR_TEXT_LIMIT * 2);
  const start = Math.max(0, at - NEAR_TEXT_LIMIT);
  const end = Math.min(text.length, at + selection.length + NEAR_TEXT_LIMIT);
  return `${start > 0 ? "…" : ""}${text.slice(start, end)}${end < text.length ? "…" : ""}`;
};

/**
 * Everything the AI dropdown is told about the current selection.
 *
 * Called at open time (and when the selection changes), never on every
 * keystroke: the walk is over the rendered document, which the editor already
 * has in memory.
 */
export const readSelectionContext = (editor: Editor, selection: string): TSelectionContext => {
  const range = selectedWords(editor);
  const dom = editor.view.dom;
  // The rendered node under the words: the marker, cell, card or field the selection is in.
  const under =
    (range?.startContainer.parentElement as HTMLElement | null) ??
    (dom as HTMLElement).querySelector(`[${OPEN_MARKER_ATTRIBUTE}]`);
  const cell = cellFromRange(editor, range);
  const card = closestFromRange(editor, range, "[data-card-id]");
  const field = closestFromRange(editor, range, "[data-field-key]");
  const block = dataBlockAt(editor);
  const sectionElement = closestFromRange(editor, range, "[data-section-id]");
  const sectionHeading =
    elementText(sectionElement?.querySelector("h1, h2, h3, h4, h5, h6")) ||
    (block?.blockId
      ? elementText(dom.querySelector(`[data-block-id="${block.blockId}"] h1, [data-block-id="${block.blockId}"] h2`))
      : "");

  const sectionKey = sectionElement?.getAttribute("data-section-key") ?? undefined;
  const heading = sectionHeading || undefined;

  const blockMarkers = block ? openMarkersInBlock(block.data) : [];
  const blockFlags = block ? flagsInBlock(block.data) : [];

  return {
    text_kind: inferTextKind(editor, selection, cell),
    section_heading: heading || undefined,
    section_key: sectionKey || undefined,
    block_type: block?.kind || undefined,
    column_label: columnLabelFor(cell),
    row_label: rowLabelFor(cell),
    card_field: fieldLabelFor(field),
    card_label: cardLabelFor(card),
    near_text: nearTextFor(editor, selection, range),
    outline: selectionOutline(editor),
    open_markers: blockMarkers,
    // The marker's own inline node, the chip beside it, or the words after "OPEN".
    selection_has_open:
      Boolean(under?.closest(`[${OPEN_MARKER_ATTRIBUTE}]`)) ||
      isOpenMarkerText(selection) ||
      isOpenMarkerAt(editor, range, selection),
    flags: blockFlags,
    comment_threads: threadsNear(editor, range),
    selection_shape: describeSelectionShape(selection),
  };
};

/** A data-table cell's display text, shared with the node views so both read one rule. */
export const dataCellText = cellText;
