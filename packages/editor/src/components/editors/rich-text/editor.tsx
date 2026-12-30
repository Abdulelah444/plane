/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { forwardRef, useCallback } from "react";
// components
import { CommentThreadClickHandler, EditorWrapper } from "@/components/editors";
import { CommentGutter } from "@/components/editors/comment-gutter";
import { BlockMenu, EditorBubbleMenu, EditorWritingMenu } from "@/components/menus";
// extensions
import { SideMenuExtension } from "@/extensions";
// plane editor imports
import { RichTextEditorAdditionalExtensions } from "@/extensions/rich-text-extensions";
// types
import type { EditorRefApi, IRichTextEditorProps } from "@/types";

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
    <EditorWrapper {...props} keepSelectionOnContextMenu extensions={getExtensions()}>
      {(editor) => (
        <>
          <EditorWritingMenu editor={editor} selectionActions={selectionActions} />
          {editor && bubbleMenuEnabled && (
            <EditorBubbleMenu
              disabledExtensions={disabledExtensions}
              editor={editor}
              extendedEditorProps={extendedEditorProps}
              flaggedExtensions={flaggedExtensions}
              selectionActions={selectionActions}
              onInlineEdit={aiHandler?.onInlineEdit}
              selectionAI={aiHandler?.selectionAI}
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
          {editor && selectionActions?.renderCommentCard && (
            // Word-style margin comments on work item descriptions: the same
            // gutter as the page editor (cards on a wide window, markers when
            // there is no room or the host asks for them).
            <CommentGutter
              editor={editor}
              onCommentThreadClick={selectionActions.onCommentThreadClick}
              onCommentThreadHover={selectionActions.onCommentThreadHover}
              activeThreadId={selectionActions.activeCommentThreadId}
              getThreadLabel={selectionActions.getCommentThreadLabel}
              label={selectionActions.commentLabel}
              expandedThreadId={
                selectionActions.expandedCommentThreadId ?? selectionActions.activeCommentThreadId ?? null
              }
              hidden={selectionActions.isCommentGutterVisible === false}
              markerOnly={selectionActions.markerOnlyGutter}
              renderCard={selectionActions.renderCommentCard}
              isDraftThread={selectionActions.isDraftCommentThread}
            />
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
