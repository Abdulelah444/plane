/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { TDataBlockCommentHandlers } from "@/extensions/data-block/extension";
import type { TSelectionAI } from "@/types/selection-ai";

export type TAIMenuProps = {
  isOpen: boolean;
  onClose: () => void;
};

/** Handlers for the template-section node, supplied by the host app. */
export type TTemplateSectionHandlers = {
  onRegenerateSection?: (context: { templateId: string; sectionId: string }) => void;
  onClearSection?: (context: { templateId: string; sectionId: string }) => void;
  getPlaceholder?: (context: { templateId: string; sectionId: string }) => string | undefined;
  /**
   * The number of open (unresolved) comment threads inside this section (or
   * block, when `blockId` is given). Shown as a small count badge; omit/return
   * 0 to hide it. `onOpenThreads` is called with the same key when clicked.
   */
  getThreadCount?: (key: { sectionId?: string; blockId?: string }) => number;
  onOpenThreads?: (key: { sectionId?: string; blockId?: string }) => void;
};

export type TAIHandler = {
  menu?: (props: TAIMenuProps) => React.ReactNode;
  /**
   * Current prompt version for a section key. A section block whose stored
   * version differs is shown with a "prompt changed" affordance so the user can
   * choose to regenerate instead of being rewritten silently.
   */
  currentSectionVersion?: (sectionKey: string) => string | undefined;
  /**
   * Regenerate one section in place. The host app owns the request; the editor
   * only decides where the result goes.
   */
  onRefreshSection?: (sectionKey: string) => void;
  /**
   * Per-section regenerate for plain heading + hint-paragraph sections (the
   * create-flow template form). The host app resolves to the new body HTML, or
   * null to leave the section untouched; the editor replaces the section body
   * in place and preserves the hint so it can be regenerated again.
   */
  onRegenerateSection?: (params: TSectionRegenerateParams) => Promise<string | null>;
  /**
   * The ``/template`` slash command. The host app opens its template picker and
   * resolves to the chosen template's section HTML (or null to cancel); the
   * editor deletes the query and inserts that HTML at the slash position.
   */
  onPickTemplate?: () => Promise<string | null>;
  /**
   * The ``/ai`` slash command, the selection bubble menu and the "AI edit" row
   * of the right-click menu. The host app owns the streaming request and the one
   * review dialog every writing surface shares; the editor hands it the task,
   * the selection and the surrounding document, and receives the accepted HTML
   * back. Returns that HTML (or null when the user discarded it, or sent it to
   * the Copilot instead) so the editor can insert it.
   */
  onInlineEdit?: (params: TInlineEditParams) => Promise<string | null>;
  /**
   * The AI dropdown on a selection: the app's facts about the document, its
   * suggestion endpoints, and what each kind of suggestion does. Supplied by the
   * host; without it the selection bar shows no AI button.
   */
  selectionAI?: TSelectionAI;
  /**
   * Handlers for the template-section node (regenerate/clear/placeholder).
   * The editor renders the node; the app owns the pipeline and the DB lookup.
   */
  templateSectionHandlers?: TTemplateSectionHandlers;
  /**
   * Comment plumbing for data blocks (the open-thread count badge shown in a
   * block's header). The editor reads the count and opens the thread list; the
   * app owns the comment store.
   */
  dataBlockCommentHandlers?: TDataBlockCommentHandlers;
};

export type TSectionRegenerateParams = {
  heading: string;
  prompt: string;
  currentBody: string;
};

/** The inline-edit request the host app resolves to a streamed draft. */
export type TInlineEditParams = {
  /** One of the inline-edit tasks: improve, shorten, lengthen, fix, tone, translate, summarise, continue, custom. */
  task: string;
  /** The user's own prompt, for the ``custom`` (``/ai``) task. */
  prompt?: string;
  /** The selected text, when the edit targets a selection. */
  selection?: string;
  /** The surrounding document text, sent as fenced context. */
  document?: string;
  /** The target tone, for the ``tone`` task. */
  tone?: string;
  /** The target language, for the ``translate`` task. */
  language?: string;
  /**
   * Whether the request may be handed to the Copilot panel instead of waiting
   * in the editor ("Run in background"). The host shows that choice only when
   * it can honour it: the host owns the panel, the editor never does.
   */
  allowBackground?: boolean;
  /**
   * Where an accepted draft goes, as a short human label ("work item
   * description", "page body", "a comment"). Shown in the review dialog and in
   * the follow-up the Copilot posts for a background request.
   */
  targetLabel?: string;
  /**
   * The text the draft will replace, as plain text. The review dialog diffs it
   * against the streamed draft, so review is a before/after, not just a
   * preview. Absent for ``continue``, which appends rather than replaces.
   */
  original?: string;
};
