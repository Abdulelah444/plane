/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

// plane imports
import { copyTextToClipboard } from "@plane/utils";
// local imports
import type { TWritingSurface } from "./writing-types";

/**
 * The clipboard side of the writing surfaces' right-click menu.
 *
 * Copy and Cut keep the editor's own clipboard shape. Capture goes through the editor's own `copy`
 * event, so its plugins (rich HTML, the `text/plane-editor-html` round-trip flavour, asset
 * duplication, link flavours) keep working unchanged and this menu never reimplements them; the write
 * then puts those flavours on the system clipboard, falling back to plain text where a browser refuses
 * a multi-flavour write.
 */

/**
 * The editor this module works with: `@tiptap/core`'s `Editor`. Typed structurally so this package
 * keeps no dependency on the editor package — `@plane/editor` depends on `@plane/blocks`, not the
 * other way round.
 */
export type TClipboardEditor = {
  view: { dom: HTMLElement };
  state: { selection: { from: number; to: number; empty: boolean }; doc: TClipboardDoc };
  chain: () => TClipboardChain;
};

/** The slice of `Editor.chain()` these rows use. */
export type TClipboardChain = {
  focus: () => TClipboardChain;
  deleteSelection: () => TClipboardChain;
  insertContentAt: (range: { from: number; to: number }, content: string) => TClipboardChain;
  selectAll: () => TClipboardChain;
  run: () => boolean;
};

/** The slice of the ProseMirror document these rows read. */
export type TClipboardDoc = {
  textContent: string;
  textBetween: (from: number, to: number) => string;
  childCount: number;
};

/** One clipboard write's payload, as captured from the editor. */
export type TEditorClipboardPayload = {
  html: string;
  /** The editor's own round-trip flavour: pasted back into a Plane editor, it stays exact. */
  planeHtml?: string;
  text: string;
};

/** Capture what the editor's own copy handler puts on the clipboard for the current selection. */
export function captureEditorClipboard(editor: TClipboardEditor): TEditorClipboardPayload {
  const event = new ClipboardEvent("copy", { bubbles: true, cancelable: true });
  editor.view.dom.dispatchEvent(event);
  return {
    html: event.clipboardData?.getData("text/html") ?? "",
    planeHtml: event.clipboardData?.getData("text/plane-editor-html") || undefined,
    text: event.clipboardData?.getData("text/plain") ?? "",
  };
}

/** Write a captured payload to the system clipboard; false when the browser refused entirely. */
export async function writeEditorClipboard(payload: TEditorClipboardPayload): Promise<boolean> {
  const { html, planeHtml, text } = payload;
  if (!html && !text) return false;
  const clipboard = typeof navigator === "undefined" ? undefined : navigator.clipboard;
  if (!clipboard) return false;
  if (typeof ClipboardItem !== "undefined" && typeof clipboard.write === "function" && html) {
    const flavours: Record<string, Blob> = {
      "text/html": new Blob([html], { type: "text/html" }),
      "text/plain": new Blob([text], { type: "text/plain" }),
    };
    if (planeHtml) flavours["text/plane-editor-html"] = new Blob([planeHtml], { type: "text/html" });
    try {
      await clipboard.write([new ClipboardItem(flavours)]);
      return true;
    } catch {
      // Some browsers reject arbitrary or multiple flavours. The text write below still works.
    }
  }
  try {
    await copyTextToClipboard(text || html);
    return true;
  } catch {
    return false;
  }
}

/** Copy the selection, then remove it — only once the clipboard actually holds the copy. */
export async function cutEditorSelection(editor: TClipboardEditor): Promise<boolean> {
  const written = await writeEditorClipboard(captureEditorClipboard(editor));
  if (!written) return false;
  return editor.chain().focus().deleteSelection().run();
}

/** Copy the selection. */
export async function copyEditorSelection(editor: TClipboardEditor): Promise<boolean> {
  return writeEditorClipboard(captureEditorClipboard(editor));
}

/**
 * Paste the clipboard at the cursor. It goes in as text through the editor's own insert path, so
 * markdown, mentions and links are parsed exactly as a keyboard paste parses them.
 */
export async function pasteIntoEditor(editor: TClipboardEditor): Promise<boolean> {
  const clipboard = typeof navigator === "undefined" ? undefined : navigator.clipboard;
  if (!clipboard?.readText) return false;
  try {
    const text = await clipboard.readText();
    if (!text) return false;
    const { from, to } = editor.state.selection;
    return editor.chain().focus().insertContentAt({ from, to }, text).run();
  } catch {
    return false;
  }
}

/** Select the whole document body: what "Select all" means inside a writing surface. */
export function selectAllInEditor(editor: TClipboardEditor): boolean {
  return editor.chain().focus().selectAll().run();
}

/**
 * Whether a right click inside the current selection must be left to cancel the browser's default
 * caret move: without it the selection disappears as the menu opens and Copy/Cut act on nothing. A
 * right click anywhere else is left alone, so the caret lands where the user clicked, as natively.
 */
export function rightClickKeepsSelection(
  selection: { empty: boolean; from: number; to: number },
  position: number | undefined
): boolean {
  if (selection.empty || position === undefined) return false;
  return selection.from <= position && position <= selection.to;
}

/** The editing surface's live state, as the menu needs to see it. */
export function getWritingSurfaceState(editor: TClipboardEditor): Omit<TWritingSurface, "editor"> {
  const { selection, doc } = editor.state;
  const hasSelection = !selection.empty || doc.textBetween(selection.from, selection.to).length > 0;
  const hasContent = doc.textContent.trim().length > 0 || doc.childCount > 1;
  const clipboard = typeof navigator === "undefined" ? undefined : navigator.clipboard;
  return { hasSelection, hasContent, canPaste: typeof clipboard?.readText === "function" };
}
