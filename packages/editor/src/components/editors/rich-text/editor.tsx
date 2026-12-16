/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { forwardRef, useCallback, useEffect } from "react";
// components
import { EditorWrapper } from "@/components/editors";
import { BlockMenu, EditorBubbleMenu } from "@/components/menus";
// constants
import { COMMENT_MARK_ATTRIBUTE } from "@/extensions/comment";
// extensions
import { SideMenuExtension } from "@/extensions";
// plane editor imports
import { RichTextEditorAdditionalExtensions } from "@/extensions/rich-text-extensions";
// types
import type { EditorRefApi, IRichTextEditorProps } from "@/types";

/**
 * Resolves a click on a comment-thread highlight in the editor body. Rendered as
 * a no-UI sibling so the listener is cleaned up with the editor.
 */
function CommentThreadClickHandler({
  editor,
  onCommentThreadClick,
}: {
  editor: import("@tiptap/core").Editor;
  onCommentThreadClick: (threadId: string) => void;
}) {
  useEffect(() => {
    if (editor.isDestroyed) return;
    const dom = editor.view.dom;
    const handleClick = (event: MouseEvent) => {
      const target = event.target as HTMLElement | null;
      const mark = target?.closest<HTMLElement>(`mark[${COMMENT_MARK_ATTRIBUTE}]`);
      const threadId = mark?.getAttribute(COMMENT_MARK_ATTRIBUTE);
      if (threadId) onCommentThreadClick(threadId);
    };
    dom.addEventListener("click", handleClick);
    return () => dom.removeEventListener("click", handleClick);
  }, [editor, onCommentThreadClick]);
  return null;
}

function RichTextEditor(props: IRichTextEditorProps) {
  const {
    aiHandler,
    bubbleMenuEnabled = true,
    disabledExtensions,
    dragDropEnabled,
    extensions: externalExtensions = [],
    fileHandler,
    flaggedExtensions,
    extendedEditorProps,
    selectionActions,
    workItemIdentifier,
  } = props;

  const getExtensions = useCallback(() => {
    const extensions = [
      ...externalExtensions,
      SideMenuExtension({
        aiEnabled: false,
        dragDropEnabled: !!dragDropEnabled,
      }),
      ...RichTextEditorAdditionalExtensions({
        aiHandler,
        disabledExtensions,
        fileHandler,
        flaggedExtensions,
        extendedEditorProps,
      }),
    ];

    return extensions;
  }, [
    aiHandler,
    dragDropEnabled,
    disabledExtensions,
    externalExtensions,
    fileHandler,
    flaggedExtensions,
    extendedEditorProps,
  ]);

  return (
    <EditorWrapper {...props} extensions={getExtensions()}>
      {(editor) => (
        <>
          {editor && bubbleMenuEnabled && (
            <EditorBubbleMenu
              disabledExtensions={disabledExtensions}
              editor={editor}
              extendedEditorProps={extendedEditorProps}
              flaggedExtensions={flaggedExtensions}
              selectionActions={selectionActions}
            />
          )}
          <BlockMenu
            editor={editor}
            flaggedExtensions={flaggedExtensions}
            disabledExtensions={disabledExtensions}
            workItemIdentifier={workItemIdentifier}
          />
          {editor && selectionActions?.onCommentThreadClick && (
            <CommentThreadClickHandler editor={editor} onCommentThreadClick={selectionActions.onCommentThreadClick} />
          )}
        </>
      )}
    </EditorWrapper>
  );
}

const RichTextEditorWithRef = forwardRef(function RichTextEditorWithRef(
  props: IRichTextEditorProps,
  ref: React.ForwardedRef<EditorRefApi>
) {
  return <RichTextEditor {...props} forwardedRef={ref as React.MutableRefObject<EditorRefApi | null>} />;
});

RichTextEditorWithRef.displayName = "RichTextEditorWithRef";

export { RichTextEditorWithRef };
