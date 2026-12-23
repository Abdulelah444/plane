/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { ClipboardOutline, CopyOutline, TextOutline } from "@makeplane/propel/icons";
import type { TContextMenuItem } from "../context-menu";
import { copyEditorSelection, cutEditorSelection, pasteIntoEditor, selectAllInEditor } from "./clipboard";
import type { TClipboardEditor } from "./clipboard";
import type { TWritingSurface } from "./writing-types";

/**
 * The rows every writing surface's right-click menu shares, in the order every editor (Word, Docs,
 * the browser's own text menu) puts them: Cut, Copy, Paste, then Select all.
 *
 * A caller adds its own rows — "Ask copilot about this" — by passing them as `extraItems`; the menu
 * draws the separator that sets them apart.
 */

export type TWritingMenuLabels = { cut: string; copy: string; paste: string; selectAll: string };

export type TWritingMenuItemsOptions = {
  /** Labels, resolved by the caller so this package stays free of an i18n dependency. */
  labels: TWritingMenuLabels;
  /** Extra rows appended after a separator — a caller's own actions. */
  extraItems?: (TContextMenuItem | null | undefined)[];
};

/** Cut / Copy / Paste / Select all for an editor-backed surface. */
export function getEditorWritingMenuItems<E extends TClipboardEditor>(
  surface: TWritingSurface<E>,
  options: TWritingMenuItemsOptions
): TContextMenuItem[] {
  const { labels } = options;
  return [
    {
      key: "cut",
      title: labels.cut,
      icon: ClipboardOutline,
      disabled: !surface.hasSelection,
      action: () => void cutEditorSelection(surface.editor),
    },
    {
      key: "copy",
      title: labels.copy,
      icon: CopyOutline,
      disabled: !surface.hasSelection,
      action: () => void copyEditorSelection(surface.editor),
    },
    {
      key: "paste",
      title: labels.paste,
      icon: ClipboardOutline,
      disabled: !surface.canPaste,
      action: () => void pasteIntoEditor(surface.editor),
    },
    {
      key: "select-all",
      title: labels.selectAll,
      icon: TextOutline,
      disabled: !surface.hasContent,
      action: () => void selectAllInEditor(surface.editor),
    },
    ...(options.extraItems ?? []).filter((item): item is TContextMenuItem => Boolean(item)),
  ];
}

/** Keys of the rows every writing menu owns. A caller's own rows must not reuse them. */
export const WRITING_MENU_ROW_KEYS = ["cut", "copy", "paste", "select-all"] as const;
