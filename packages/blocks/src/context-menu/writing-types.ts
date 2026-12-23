/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { TContextMenuItem } from "../context-menu";
import type { TClipboardEditor } from "./clipboard";

/** Where a writing menu opens, in viewport pixels, so a non-editor surface can pin its menu there. */
export type TWritingMenuPosition = { x: number; y: number };

/**
 * A rich-text writing surface, as the writing menu needs to see it. The editor package implements
 * these four answers with its own clipboard helpers; a plain text field implements them with whatever
 * "copy" means for that field.
 */
export type TWritingSurface<E extends TClipboardEditor = TClipboardEditor> = {
  editor: E;
  /** Whether there is a selection the Cut and Copy rows can act on. */
  hasSelection: boolean;
  /** Whether the surface holds anything the Select all row can select. */
  hasContent: boolean;
  /** Whether the clipboard can be read, which decides whether Paste can act. */
  canPaste: boolean;
};

export type TWritingMenuContext = TWritingMenuPosition & TWritingSurface;

/** What a writing menu calls when its own rows cannot act — a host's copilot, for instance. */
export type TWritingMenuExtraItems = (TContextMenuItem | null | undefined)[];
