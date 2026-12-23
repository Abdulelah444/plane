/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { EditorProps } from "@tiptap/pm/view";
// plane utils
import { cn } from "@plane/utils";
// helpers
import { processAssetDuplication } from "@/helpers/paste-asset";
import { rightClickKeepsSelection } from "@plane/blocks/context-menu";

type TArgs = {
  editorClassName: string;
  /**
   * Keep the current selection when a right click lands inside it. Adapters that render Plane's own
   * right-click menu set this: the menu's Copy/Cut rows need the selection the user right-clicked on,
   * and the browser would otherwise collapse it. Editors with no such menu leave it off and keep the
   * native behaviour.
   */
  keepSelectionOnContextMenu?: boolean;
};

export const CoreEditorProps = (props: TArgs): EditorProps => {
  const { editorClassName, keepSelectionOnContextMenu = false } = props;

  return {
    attributes: {
      class: cn(
        "prose-brand prose-headings:font-display font-default max-w-full prose focus:outline-none",
        editorClassName
      ),
    },
    handleDOMEvents: {
      contextmenu: (view, event) => {
        if (!keepSelectionOnContextMenu) return false;
        const position = view.posAtCoords({ left: event.clientX, top: event.clientY })?.pos;
        return rightClickKeepsSelection(view.state.selection, position);
      },
      keydown: (_view, event) => {
        // prevent default event listeners from firing when slash command is active
        if (["ArrowUp", "ArrowDown", "Enter"].includes(event.key)) {
          const slashCommand = document.querySelector("#slash-command");
          if (slashCommand) {
            return true;
          }
        }
      },
    },
    handlePaste: (view, event) => {
      if (!event.clipboardData) return false;

      const htmlContent = event.clipboardData.getData("text/plane-editor-html");
      if (!htmlContent) return false;

      const { processedHtml } = processAssetDuplication(htmlContent);
      view.pasteHTML(processedHtml);
      return true;
    },
  };
};
