/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { forwardRef, useMemo } from "react";
// components
import { CommentThreadClickHandler, EditorWrapper } from "@/components/editors";
import { EditorBubbleMenu, EditorWritingMenu } from "@/components/menus";
// extensions
import { EnterKeyExtension } from "@/extensions";
// types
import type { EditorRefApi, ILiteTextEditorProps } from "@/types";

function LiteTextEditor(props: ILiteTextEditorProps) {
  const {
    onEnterKeyPress,
    disabledExtensions,
    extensions: externalExtensions = [],
    extendedEditorProps,
    flaggedExtensions,
    selectionActions,
    aiHandler,
  } = props;

  const extensions = useMemo(() => {
    const resolvedExtensions = [...externalExtensions];

    if (!disabledExtensions?.includes("enter-key")) {
      resolvedExtensions.push(EnterKeyExtension(onEnterKeyPress));
    }

    return resolvedExtensions;
  }, [externalExtensions, disabledExtensions, onEnterKeyPress]);

  // A comment body is plain text, so it gets a selection bar only when a caller
  // has something to offer on a selection (quote this text into a new comment).
  // Without that, the editor stays as lean as it was.
  // The AI button is one more thing a caller can offer on a selection.
  const hasSelectionActions = Boolean(selectionActions?.onCommentSelection || aiHandler?.selectionAI);

  return (
    <EditorWrapper {...props} keepSelectionOnContextMenu extensions={extensions}>
      {(editor) => (
        <>
          <EditorWritingMenu editor={editor} selectionActions={selectionActions} />
          {hasSelectionActions && (
            <EditorBubbleMenu
              editor={editor}
              disabledExtensions={disabledExtensions ?? []}
              extendedEditorProps={extendedEditorProps}
              flaggedExtensions={flaggedExtensions ?? []}
              selectionActions={selectionActions}
              onInlineEdit={aiHandler?.onInlineEdit}
              selectionAI={aiHandler?.selectionAI}
            />
          )}
          {selectionActions?.onCommentThreadClick && (
            <CommentThreadClickHandler editor={editor} onCommentThreadClick={selectionActions.onCommentThreadClick} />
          )}
        </>
      )}
    </EditorWrapper>
  );
}

const LiteTextEditorWithRef = forwardRef(function LiteTextEditorWithRef(
  props: ILiteTextEditorProps,
  ref: React.ForwardedRef<EditorRefApi>
) {
  return <LiteTextEditor {...props} forwardedRef={ref as React.MutableRefObject<EditorRefApi | null>} />;
});

LiteTextEditorWithRef.displayName = "LiteTextEditorWithRef";

export { LiteTextEditorWithRef };
