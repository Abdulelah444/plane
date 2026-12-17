/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { TDataBlockCommentHandlers } from "@/extensions/data-block/extension";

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
