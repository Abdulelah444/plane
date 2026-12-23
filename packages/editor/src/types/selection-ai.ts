/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

/*
 * What the host app supplies to the AI selection dropdown.
 *
 * The editor knows the selection and the document; the app knows what the
 * document *is* (a work item, a page, a comment), what state the item is in, how
 * to open the Copilot, how to propose a change, and where its model endpoints
 * are. This file is that seam: one small object the app fills in, and the narrow
 * types it fills in with.
 */

import type { TSelectionContext } from "@/helpers/selection-context";
import type { TSelectionSuggestion } from "@/helpers/selection-suggestions";

/** The host's facts about the document the selection sits in. */
export type TSelectionDocumentInfo = {
  /** What the document is: `work item`, `page`, `comment`, `module`… */
  type: string;
  /** Its title, as the person would name it ("Tenancy module", `OWNIT-12`). */
  title: string;
  /** The item's state, when it has one ("In Progress"). */
  state?: string;
  /** The writing surface, in words ("the work item description"). */
  surface?: string;
};

/** What the server answered about a selection, as the dropdown reads it. */
export type TSelectionSuggestionReply = {
  /** Chosen by rule, with no model call. */
  instant: TSelectionSuggestion[];
  /** Inferred from the selection and its document; grows while it streams. */
  inferred: TSelectionSuggestion[];
  /** True while the inferred list is still streaming in. */
  isStreaming: boolean;
  /** Why the inferred list is empty, when it is (no provider, switched off). */
  reason?: string;
  /** True once the answer is complete and may be cached. */
  isComplete: boolean;
};

/**
 * The endpoints the dropdown talks to. The app passes its own service calls so
 * the editor never learns a URL or a transport; a surface without a provider
 * simply answers an empty list.
 */
export type TSelectionSuggestionsPort = {
  /**
   * Ask for suggestions. `onPartial` is called as the list streams, and the
   * returned promise settles with the complete answer. Throwing is allowed: the
   * dropdown keeps whatever it already has (the instant rows).
   */
  request: (args: {
    selection: string;
    context: TSelectionContext & Partial<TSelectionDocumentInfo>;
    signal?: AbortSignal;
    onPartial?: (reply: TSelectionSuggestionReply) => void;
    /**
     * A list this device kept for the same selection from an earlier answer. The server
     * falls back to it when the model cannot answer right now, so a transient failure
     * never empties the dropdown.
     */
    cached?: TSelectionSuggestion[];
  }) => Promise<TSelectionSuggestionReply>;
  /** Record that a suggestion kind was picked, for the ranking. Never the text. */
  recordPick?: (args: { kind: TSelectionSuggestion["kind"]; textKind?: string; sectionKey?: string }) => void;
  /** The kinds that work best in this context, most useful first. */
  rankHints?: (args: { textKind?: string; sectionKey?: string }) => string[];
};

/** What a chosen suggestion asks the editor (and, through it, the app) to do. */
export type TSelectionSuggestionHandlers = {
  /** `edit`: rewrite the selection with the instruction; the app streams a draft and reviews it. */
  onInlineEdit: (args: {
    task: "custom";
    prompt: string;
    selection: string;
    document: string;
    targetLabel?: string;
  }) => Promise<string | null>;
  /** `answer`: open the Copilot with the selection as context and the question already asked. */
  onAskCopilot: (args: { text: string; question: string }) => void;
  /** `check`: ask the Copilot to compare the selection with the document and report what does not match. */
  onCheck: (args: { text: string; question: string }) => void;
  /** `do`: propose an action on an approval card (create a work item, add a comment, fill a cell). */
  onPropose: (args: { text: string; action: string; instruction: string }) => void;
};

/** The whole seam: the host's facts, its endpoints and its actions. */
export type TSelectionAI = {
  documentInfo: TSelectionDocumentInfo;
  port: TSelectionSuggestionsPort;
  handlers: TSelectionSuggestionHandlers;
  /** The setting that turns inferred suggestions off (the text box and "More" remain). */
  suggestionsEnabled?: boolean;
  /** The keyboard shortcut that opens the dropdown on the current selection. */
  shortcutLabel?: string;
};
