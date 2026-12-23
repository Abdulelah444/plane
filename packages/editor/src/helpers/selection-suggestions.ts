/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

/*
 * The pure rules of the editor's AI selection dropdown.
 *
 * What is here needs neither a model nor the DOM, so the behaviour that makes
 * the dropdown feel fast (instant rows, the 400 ms stillness, the cache key)
 * is unit-testable on its own. The React layer (hooks/use-selection-suggestions)
 * only wires these to React state and the network.
 */

/** The four things a suggestion can do, in the order the dropdown lists them. */
export const SELECTION_SUGGESTION_KINDS = ["edit", "answer", "check", "do"] as const;
export type TSelectionSuggestionKind = (typeof SELECTION_SUGGESTION_KINDS)[number];

/** What kind of text the selection is (mirrors the API's own list). */
export const SELECTION_TEXT_KINDS = ["prose", "code", "list", "table_cell", "test_name", "task_row"] as const;
export type TSelectionTextKind = (typeof SELECTION_TEXT_KINDS)[number];

/** One action the dropdown offers for the selection, as the server describes it. */
export type TSelectionSuggestion = {
  kind: TSelectionSuggestionKind;
  /** A short verb phrase (at most six words) that says what will happen. */
  label: string;
  /** How to carry it out — the instruction a model is given. */
  instruction: string;
  /** Chosen by rule, before any model call. */
  instant?: boolean;
  /** For a `do` suggestion: the approval action it proposes. */
  action?: string;
};

/** A suggestion as the dropdown renders it: a stable id added for keys and records. */
export type TSelectionSuggestionRow = TSelectionSuggestion & { id: string };

/** The part of a selection the cache key fingerprints (never the whole document). */
export type TSelectionImage = {
  /** The selected words themselves. */
  selection: string;
  /** The document's title, which the prompt names, so a rename asks again. */
  title: string;
  /** An inline-edit exclusion the surface may impose (see `omitSelection`). */
  omit: string;
};

/**
 * The part of a selection the cache key fingerprints.
 *
 * Only what the inference *depends on* is kept: the selection, the document's
 * title (which the prompt names) and any inline-edit exclusion the surface
 * applies. It deliberately leaves out the document-version stamp, which the
 * caller mixes in separately.
 */
export const selectionImage = (args: { selection: string; documentTitle: string; omit?: string }): TSelectionImage => ({
  selection: args.selection,
  title: args.documentTitle,
  omit: args.omit ?? "",
});

/**
 * The long, deliberately cheap cache key for one suggestion request.
 *
 * X, not a hash: collisions must be impossible, or a stale list could be shown
 * for a different selection. Only the selection and its document's title are
 * fingerprinted — not the document's version, because the request's prompt does
 * not depend on the rest of the document, and a cached list surviving an edit
 * elsewhere is exactly what makes reopening instant.
 */
export const selectionSuggestionsCacheKey = (image: TSelectionImage): string =>
  [image.title, image.omit, image.selection].join("\u0000");

/**
 * The same selection, the same text kind, the same document: one learned entry,
 * whether the answer came from the rules or from a model. Only what a person's
 * habits depend on is kept — never the selection itself.
 */
export const selectionInsightKey = (image: TSelectionImage, textKind?: string): string =>
  [image.title, textKind ?? "", image.selection].join("\u0000");

/** How long a selection must be still (and unchanged) before the model is asked. */
export const SELECTION_STILL_MS = 400;

/** The width below which a phone's selection menu opens as a bottom sheet. */
export const PHONE_QUERY = "(max-width: 640px)";

/** The letter of the shortcut that opens the dropdown on a selection (Cmd/Ctrl + J). */
export const SELECTION_AI_SHORTCUT_KEY = "j";

/**
 * The context a pick is recorded under: the text kind and the templated
 * section's key — never the text, the label or anything a person wrote.
 */
export type TSelectionPickContext = { text_kind?: string; section_key?: string };

/**
 * The fixed actions under "More": the row of sparkle buttons this dropdown
 * replaces, kept so nothing a person relied on is lost.
 */
export const LEGACY_SELECTION_ACTIONS: {
  key: string;
  label: string;
  task: string;
  extra?: { tone?: string; language?: string };
}[] = [
  { key: "improve", label: "Rewrite more clearly", task: "improve" },
  { key: "shorten", label: "Shorten", task: "shorten" },
  { key: "lengthen", label: "Expand", task: "lengthen" },
  { key: "fix", label: "Fix grammar and spelling", task: "fix" },
  { key: "tone", label: "Change tone", task: "tone", extra: { tone: "professional" } },
  { key: "translate", label: "Translate", task: "translate", extra: { language: "English" } },
];

/**
 * A placeholder row that keeps its space while the inferred suggestion arrives.
 *
 * Only the rows that are still missing get a skeleton, so nothing jumps when
 * the list grows.
 */
export const selectionSkeletonRows = (have: number, want: number): number[] =>
  Array.from({ length: Math.max(0, want - have) }, (_, index) => index);
