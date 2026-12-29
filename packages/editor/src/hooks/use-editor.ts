/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { getSchema } from "@tiptap/core";
import { useEditorState, useEditor as useTiptapEditor } from "@tiptap/react";
import { useImperativeHandle, useEffect, useMemo } from "react";
import type { MarkdownStorage } from "tiptap-markdown";
// extensions
import { CoreEditorExtensions } from "@/extensions";
// constants
import { CORE_EDITOR_META } from "@/constants/meta";
// helpers
import { getEditorRefHelpers } from "@/helpers/editor-ref";
import { unknownSchemaExtensions } from "@/helpers/unknown-schema";
// props
import { CoreEditorProps } from "@/props";
// types
import type { TEditorHookProps } from "@/types";

declare module "@tiptap/core" {
  interface Storage {
    markdown: MarkdownStorage;
  }
}

export const useEditor = (props: TEditorHookProps) => {
  const {
    aiHandler,
    autofocus = false,
    disabledExtensions,
    documentSource,
    visualPlace,
    editable = true,
    editorClassName = "",
    editorProps = {},
    enableHistory,
    extendedEditorProps,
    extensions = [],
    fileHandler,
    flaggedExtensions,
    forwardedRef,
    getEditorMetaData,
    handleEditorReady,
    id = "",
    initialValue,
    isTouchDevice,
    keepSelectionOnContextMenu,
    mentionHandler,
    onAssetChange,
    onChange,
    onEditorFocus,
    onTransaction,
    placeholder,
    showPlaceholderOnEmpty,
    tabIndex,
    provider,
    value,
  } = props;

  // Build the extension set once, then add a neutral placeholder for any node or
  // mark the collaborative document carries that this schema does not know —
  // otherwise y-tiptap throws on the unknown name and deletes the surrounding
  // content. (`getSchema` is only needed when a provider is present.)
  const editorExtensions = useMemo(() => {
    const base = [
      ...CoreEditorExtensions({
        aiHandler,
        disabledExtensions,
        documentSource,
        visualPlace,
        editable,
        enableHistory,
        extendedEditorProps,
        fileHandler,
        flaggedExtensions,
        getEditorMetaData,
        isTouchDevice,
        mentionHandler,
        placeholder,
        showPlaceholderOnEmpty,
        tabIndex,
        provider,
      }),
      ...extensions,
    ];
    if (!provider?.document) return base;
    try {
      const placeholders = unknownSchemaExtensions(provider.document, getSchema(base));
      return placeholders.length ? [...base, ...placeholders] : base;
    } catch (error) {
      console.error("Could not check the document for unknown nodes/marks:", error);
      return base;
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    aiHandler,
    disabledExtensions,
    documentSource,
    visualPlace,
    editable,
    enableHistory,
    extendedEditorProps,
    fileHandler,
    flaggedExtensions,
    getEditorMetaData,
    isTouchDevice,
    mentionHandler,
    placeholder,
    showPlaceholderOnEmpty,
    tabIndex,
    provider,
    extensions,
  ]);

  const editor = useTiptapEditor(
    {
      editable,
      immediatelyRender: false,
      shouldRerenderOnTransaction: false,
      autofocus,
      parseOptions: { preserveWhitespace: true },
      editorProps: {
        ...CoreEditorProps({
          editorClassName,
          keepSelectionOnContextMenu,
        }),
        ...editorProps,
      },
      extensions: editorExtensions,
      content: initialValue,
      onCreate: () => handleEditorReady?.(true),
      onTransaction: () => {
        onTransaction?.();
      },
      onUpdate: ({ editor: updatedEditor, transaction }) => {
        // Comment-mark transactions are applied/removed immediately for the
        // visual highlight; they are persisted by the comment path, not by the
        // debounced body save, so they must not emit a document change.
        if (transaction?.getMeta(CORE_EDITOR_META.SKIP_ON_CHANGE)) return;
        // Check if this update is only due to migration update
        const isMigrationUpdate = transaction?.getMeta("uniqueIdOnlyChange") === true;
        onChange?.(updatedEditor.getJSON(), updatedEditor.getHTML(), { isMigrationUpdate });
      },
      onDestroy: () => handleEditorReady?.(false),
      onFocus: onEditorFocus,
    },
    [editable]
  );

  // Effect for syncing SWR data
  useEffect(() => {
    // value is null when intentionally passed where syncing is not yet
    // supported and value is undefined when the data from swr is not populated
    if (value == null) return;
    // A destroyed editor (e.g. being recreated after `editable` flips) has its storage reset to {}
    if (editor && !editor.isDestroyed) {
      const isUploadInProgress = editor.storage.utility?.uploadInProgress;
      if (!isUploadInProgress) {
        try {
          editor.commands.setContent(value, { emitUpdate: false, parseOptions: { preserveWhitespace: true } });
          if (editor.state.selection) {
            const docLength = editor.state.doc.content.size;
            const relativePosition = Math.min(editor.state.selection.from, docLength - 1);
            editor.commands.setTextSelection(relativePosition);
          }
        } catch (error) {
          console.error("Error syncing editor content with external value:", error);
        }
      }
    }
  }, [editor, value, id]);

  // update assets upload status
  useEffect(() => {
    if (!editor || editor.isDestroyed) return;
    const assetsUploadStatus = fileHandler.assetsUploadStatus;
    editor.commands.updateAssetsUploadStatus?.(assetsUploadStatus);
  }, [editor, fileHandler.assetsUploadStatus]);

  // subscribe to assets list changes
  const assetsList = useEditorState({
    editor,
    selector: ({ editor: currentEditor }) => ({
      assets: currentEditor?.storage.utility?.assetsList ?? [],
    }),
  });
  // trigger callback when assets list changes
  useEffect(() => {
    const assets = assetsList?.assets;
    if (!assets || !onAssetChange) return;
    onAssetChange(assets);
  }, [assetsList?.assets, onAssetChange]);

  useImperativeHandle(
    forwardedRef,
    () =>
      getEditorRefHelpers({
        editor,
        getEditorMetaData,
        provider,
      }),
    [editor, getEditorMetaData, provider]
  );

  if (!editor) {
    return null;
  }

  return editor;
};
