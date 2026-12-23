/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { Editor } from "@tiptap/react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
// plane imports
import { getEditorWritingMenuItems, getWritingSurfaceState, WritingMenu } from "@plane/blocks/context-menu";
import type { TWritingSurface } from "@plane/blocks/context-menu";
// types
import type { TEditorSelectionActions } from "@/types";

type Props = {
  editor: Editor;
  /**
   * The surface's selection actions. The "AI edit" and "Ask copilot" rows are built by the host app
   * (it owns the copilot, what is on screen, and the labels); a missing row is simply not shown.
   */
  selectionActions?: TEditorSelectionActions;
};

/** The four rows' labels, in their fixed order. */
const LABELS = { cut: "Cut", copy: "Copy", paste: "Paste", selectAll: "Select all" };

/** Whether the clipboard can be read at all: what decides if the Paste row may act. */
const canReadClipboard = () => typeof navigator !== "undefined" && typeof navigator.clipboard?.readText === "function";

/**
 * The right-click menu every writing surface shows in place of the browser's own: Cut, Copy, Paste
 * and Select all over a Plane-themed menu, plus the host's own rows ("AI edit", "Ask copilot") when it
 * offers them and the copilot's inline entry points are on.
 *
 * Attached to the editor's DOM node, so it covers the body, its embeds and the blocks drawn inside
 * it. Its rows are rebuilt against the editor's live state on every change and again as the menu
 * opens, so Cut and Copy are enabled exactly when there is a selection to act on.
 */
export function EditorWritingMenu(props: Props) {
  const { editor, selectionActions } = props;
  // refs
  const editorRef = useRef<HTMLElement | null>(editor.view.dom);
  editorRef.current = editor.view.dom;
  // states
  const [surface, setSurface] = useState<TWritingSurface>(() => ({
    editor,
    ...getWritingSurfaceState(editor),
    canPaste: canReadClipboard(),
  }));

  // Re-read the editor whenever its document changes, so a selection made after the first render (or
  // brought in by a collaborative round trip) is what the rows act on.
  useEffect(() => {
    const refresh = () => setSurface({ editor, ...getWritingSurfaceState(editor), canPaste: canReadClipboard() });
    refresh();
    editor.on("update", refresh);
    editor.on("selectionUpdate", refresh);
    return () => {
      editor.off("update", refresh);
      editor.off("selectionUpdate", refresh);
    };
  }, [editor]);

  // Re-read once more as the menu opens: a selection that changed on the same tick must be honoured.
  const handleBeforeOpen = useCallback(() => {
    setSurface({ editor, ...getWritingSurfaceState(editor), canPaste: canReadClipboard() });
  }, [editor]);

  const items = useMemo(
    () =>
      getEditorWritingMenuItems(surface, {
        labels: LABELS,
        extraItems: [selectionActions?.aiEditMenuItem?.(), selectionActions?.askCopilotMenuItem?.()],
      }),
    [selectionActions, surface]
  );

  return <WritingMenu parentRef={editorRef} items={items} onBeforeOpen={handleBeforeOpen} />;
}
