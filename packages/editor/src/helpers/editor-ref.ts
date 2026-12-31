/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { HocuspocusProvider } from "@hocuspocus/provider";
import type { Editor } from "@tiptap/core";
import { DOMSerializer } from "@tiptap/pm/model";
import * as Y from "yjs";
// plane imports
import { convertHTMLToMarkdown, stripCommentMarks } from "@plane/utils";
// components
import { getEditorMenuItems } from "@/components/menus";
// constants
import { CORE_EXTENSIONS } from "@/constants/extension";
import { CORE_EDITOR_META } from "@/constants/meta";
// types
import type { EditorRefApi, IEditorProps, TEditorCommands } from "@/types";
// local imports
import { documentHasSpot, documentHasThread } from "./comment-mark-doc";
import { insertCommentSpotAtSelection } from "./comment-spot";
import { getParagraphCount } from "./common";
import {
  flashCommentThread,
  getCommentThreadAtSelection,
  getCommentThreadLocations,
  getCommentThreadPositions,
  getDraftCommentAnchor,
  getSelectedPlainText,
  getSelectionContext,
  insertCommentSpotAtPosition,
  revealCommentThread,
  scrollToCommentThread,
  setActiveCommentThread,
  setCommentThreadAriaLabels,
  setCommentMarkOnRange,
  setCommentThreadOnSelection,
  removeCommentThread,
  setResolvedCommentThreads,
} from "./comment-thread";
import {
  getDraftCommentThreads,
  removeDraftComment,
  setDraftCommentOnSelection,
  setDraftSpotAtCaret,
} from "@/plugins/draft-comment";
import { insertContentAtSavedSelection } from "./insert-content-at-cursor-position";
import { scrollSummary, scrollToNodeViaDOMCoordinates } from "./scroll-to-node";

type TArgs = Pick<IEditorProps, "getEditorMetaData"> & {
  editor: Editor | null;
  provider: HocuspocusProvider | undefined;
};

export const getEditorRefHelpers = (args: TArgs): EditorRefApi => {
  const { editor, getEditorMetaData, provider } = args;

  return {
    blur: () => editor?.commands.blur(),
    clearEditor: (emitUpdate = false) => {
      editor?.chain().setMeta(CORE_EDITOR_META.SKIP_FILE_DELETION, true).clearContent(emitUpdate).run();
    },
    createSelectionAtCursorPosition: () => {
      if (!editor) return;
      const { empty } = editor.state.selection;

      if (empty) {
        // Get the text content and position info
        const { $from } = editor.state.selection;
        const textContent = $from.parent.textContent;
        const posInNode = $from.parentOffset;

        // Find word boundaries
        let start = posInNode;
        let end = posInNode;

        // Move start position backwards until we hit a word boundary
        while (start > 0 && /\w/.test(textContent[start - 1])) {
          start--;
        }

        // Move end position forwards until we hit a word boundary
        while (end < textContent.length && /\w/.test(textContent[end])) {
          end++;
        }

        // If we found a word, select it using editor commands
        if (start !== end) {
          const from = $from.start() + start;
          const to = $from.start() + end;
          editor.commands.setTextSelection({ from, to });
        }
      }
    },
    getDocument: () => {
      const documentBinary = provider?.document ? Y.encodeStateAsUpdate(provider?.document) : null;
      const documentHTML = editor?.getHTML() ?? "<p></p>";
      const documentJSON = editor?.getJSON() ?? null;

      return {
        binary: documentBinary,
        html: documentHTML,
        json: documentJSON,
      };
    },
    getDocumentInfo: () => ({
      characters: editor?.storage.characterCount?.characters?.() ?? 0,
      paragraphs: getParagraphCount(editor?.state),
      words: editor?.storage.characterCount?.words?.() ?? 0,
    }),
    getHeadings: () => (editor ? editor.storage.headingsList?.headings : []),
    getMarkDown: () => {
      if (!editor) return "";
      const editorHTML = editor.getHTML();
      const metaData = getEditorMetaData(editorHTML);
      // convert to markdown
      const markdown = convertHTMLToMarkdown({
        description_html: editorHTML,
        metaData,
      });
      return markdown;
    },
    copyMarkdownToClipboard: () => {
      if (!editor) return false;

      const html = editor.getHTML();
      const metaData = getEditorMetaData(html);
      const markdown = convertHTMLToMarkdown({
        description_html: html,
        metaData,
      });
      // Comment marks and spots stay in the page, never in a copied document.
      const cleanHtml = stripCommentMarks(html);

      let copied = false;
      const copyHandler = (event: ClipboardEvent) => {
        event.preventDefault();
        event.clipboardData?.setData("text/plain", markdown);
        event.clipboardData?.setData("text/html", cleanHtml);
        event.clipboardData?.setData("text/plane-editor-html", cleanHtml);
        // Only claim success when the clipboard actually took the content.
        copied = Boolean(event.clipboardData) && markdown.length + cleanHtml.length > 0;
        document.removeEventListener("copy", copyHandler);
      };

      document.addEventListener("copy", copyHandler);
      // execCommand returning false means the browser refused the copy.
      const accepted = document.execCommand("copy");
      return accepted && copied;
    },
    isAnyDropbarOpen: () => {
      if (!editor) return false;
      const utilityStorage = editor.storage.utility;
      return utilityStorage.activeDropbarExtensions.length > 0;
    },
    scrollSummary: (marking) => {
      if (!editor) return;
      scrollSummary(editor, marking);
    },
    setEditorValue: (content, emitUpdate = false) => {
      editor
        ?.chain()
        .setMeta(CORE_EDITOR_META.SKIP_FILE_DELETION, true)
        .setMeta(CORE_EDITOR_META.INTENTIONAL_DELETION, true)
        .setContent(content, { emitUpdate, parseOptions: { preserveWhitespace: true } })
        .run();
    },
    emitRealTimeUpdate: (message) => provider?.sendStateless(message),
    executeMenuItemCommand: (props) => {
      const { itemKey } = props;
      const editorItems = getEditorMenuItems(editor);

      const getEditorMenuItem = (key: TEditorCommands) => editorItems.find((item) => item.key === key);

      const item = getEditorMenuItem(itemKey);
      if (item) {
        item.command(props);
      } else {
        console.warn(`No command found for item: ${itemKey}`);
      }
    },
    focus: (position) => editor?.commands.focus(position),
    getCoordsFromPos: (pos) => editor?.view.coordsAtPos(pos ?? editor.state.selection.from),
    getCurrentCursorPosition: () => editor?.state.selection.from,
    getAttributesWithExtendedMark: (mark, attribute) => {
      if (!editor) return;
      editor.commands.extendMarkRange(mark);
      return editor.getAttributes(attribute);
    },
    getSelectedText: () => {
      if (!editor) return null;

      const { state } = editor;
      const { from, to, empty } = state.selection;

      if (empty) return null;

      const nodesArray: string[] = [];
      state.doc.nodesBetween(from, to, (node, _pos, parent) => {
        if (parent === state.doc && editor) {
          const serializer = DOMSerializer.fromSchema(editor.schema);
          const dom = serializer.serializeNode(node);
          const tempDiv = document.createElement("div");
          tempDiv.appendChild(dom);
          nodesArray.push(tempDiv.innerHTML);
        }
      });
      const selection = nodesArray.join("");
      return selection;
    },
    getSelectedPlainText: () => {
      if (!editor) return "";
      return getSelectedPlainText(editor);
    },
    hasCommentThread: (threadId) => {
      if (!editor) return false;
      return (
        documentHasThread(editor.state.doc, "comment", threadId) ||
        documentHasSpot(editor.state.doc, "commentSpot", threadId)
      );
    },
    newCommentAtCaret: (threadId) => {
      if (!editor) return null;
      return insertCommentSpotAtSelection(editor, threadId);
    },
    setDraftCommentOnSelection: (threadId) => {
      if (!editor) return false;
      return setDraftCommentOnSelection(editor, threadId);
    },
    setDraftSpotAtCaret: (threadId) => {
      if (!editor) return null;
      if (!setDraftSpotAtCaret(editor, threadId)) return null;
      // The caller needs the caret's context to store on the comment; read it here
      // while the selection is still at the caret.
      return { threadId, ...getSelectionContext(editor) };
    },
    removeDraftComment: (threadId) => {
      if (!editor) return false;
      return removeDraftComment(editor, threadId);
    },
    getDraftCommentThreads: () => {
      if (!editor) return [];
      return getDraftCommentThreads(editor);
    },
    getDraftCommentAnchor: (threadId) => {
      if (!editor) return null;
      return getDraftCommentAnchor(editor, threadId);
    },
    setCommentMarkOnRange: (threadId, from, to) => {
      if (!editor) return false;
      return setCommentMarkOnRange(editor, threadId, from, to);
    },
    insertCommentSpotAtPosition: (threadId, pos) => {
      if (!editor) return false;
      return insertCommentSpotAtPosition(editor, threadId, pos);
    },
    getSelectionContext: () => {
      if (!editor) return { prefix: "", suffix: "" };
      return getSelectionContext(editor);
    },
    getCommentThreadAtSelection: () => {
      if (!editor) return null;
      return getCommentThreadAtSelection(editor);
    },
    setCommentThreadOnSelection: (threadId) => {
      if (!editor) return false;
      return setCommentThreadOnSelection(editor, threadId);
    },
    removeCommentThread: (threadId) => {
      if (!editor) return false;
      return removeCommentThread(editor, threadId);
    },
    scrollToCommentThread: (threadId, behavior = "smooth") => {
      if (!editor) return false;
      return scrollToCommentThread(editor, threadId, behavior);
    },
    flashCommentThread: (threadId, duration) => {
      if (!editor) return false;
      return flashCommentThread(editor, threadId, duration);
    },
    revealCommentThread: (threadId, behavior = "smooth") => {
      if (!editor) return false;
      return revealCommentThread(editor, threadId, behavior);
    },
    setActiveCommentThread: (threadId) => {
      if (!editor) return;
      setActiveCommentThread(editor, threadId);
    },
    setCommentThreadAriaLabels: (labels) => {
      if (!editor) return;
      setCommentThreadAriaLabels(editor, labels);
    },
    setResolvedCommentThreads: (threadIds) => {
      if (!editor) return 0;
      return setResolvedCommentThreads(editor, threadIds);
    },
    getCommentThreadLocations: () => {
      if (!editor) return [];
      return getCommentThreadLocations(editor);
    },
    getCommentThreadPositions: () => {
      if (!editor) return {};
      return getCommentThreadPositions(editor);
    },
    getDocumentText: () => {
      if (!editor) return "";
      return editor.state.doc.textBetween(0, editor.state.doc.content.size, "\n", "\n");
    },
    insertText: (contentHTML, insertOnNextLine) => {
      if (!editor) return;
      const { from, to, empty } = editor.state.selection;
      if (empty) return;
      if (insertOnNextLine) {
        // move cursor to the end of the selection and insert a new line
        editor.chain().focus().setTextSelection(to).insertContent("<br />").insertContent(contentHTML).run();
      } else {
        // replace selected text with the content provided
        editor.chain().focus().deleteRange({ from, to }).insertContent(contentHTML).run();
      }
    },
    insertAISectionBlock: ({ sectionKey, name, version, contentHTML, layout }) => {
      if (!editor) return;
      editor.commands.insertAISection({ sectionKey, name, version, contentHTML, layout: layout as never });
    },
    insertAISectionBlocks: (blocks) => {
      if (!editor) return;
      editor.commands.insertAISections(blocks.map((block) => ({ ...block, layout: block.layout as never })));
    },
    insertTemplateSections: (sections) => {
      if (!editor) return;
      editor.commands.insertTemplateSections(sections);
    },
    insertContent: (html) => {
      if (!editor) return;
      editor.commands.setContent(html);
    },
    isEditorReadyToDiscard: () => editor?.storage?.utility?.uploadInProgress === false,
    isMenuItemActive: (props) => {
      const { itemKey } = props;
      const editorItems = getEditorMenuItems(editor);

      const getEditorMenuItem = (key: TEditorCommands) => editorItems.find((item) => item.key === key);
      const item = getEditorMenuItem(itemKey);
      if (!item) return false;

      return item.isActive(props);
    },
    listenToRealTimeUpdate: () => provider && { on: provider.on.bind(provider), off: provider.off.bind(provider) },
    onDocumentInfoChange: (callback) => {
      const handleDocumentInfoChange = () => {
        if (!editor?.storage) return;
        callback({
          characters: editor.storage.characterCount?.characters?.() ?? 0,
          paragraphs: getParagraphCount(editor?.state),
          words: editor.storage.characterCount?.words?.() ?? 0,
        });
      };

      // Subscribe to update event emitted from character count extension
      editor?.on("update", handleDocumentInfoChange);
      // Return a function to unsubscribe to the continuous transactions of
      // the editor on unmounting the component that has subscribed to this
      // method
      return () => {
        editor?.off("update", handleDocumentInfoChange);
      };
    },
    onHeadingChange: (callback) => {
      const handleHeadingChange = () => {
        if (!editor) return;
        const headings = editor.storage.headingsList?.headings;
        if (headings) {
          callback(headings);
        }
      };

      // Subscribe to update event emitted from headers extension
      editor?.on("update", handleHeadingChange);
      // Return a function to unsubscribe to the continuous transactions of
      // the editor on unmounting the component that has subscribed to this
      // method
      return () => {
        editor?.off("update", handleHeadingChange);
      };
    },
    onStateChange: (callback) => {
      // Subscribe to editor state changes
      editor?.on("transaction", callback);

      // Return a function to unsubscribe to the continuous transactions of
      // the editor on unmounting the component that has subscribed to this
      // method
      return () => {
        editor?.off("transaction", callback);
      };
    },
    redo: () => editor?.commands.redo(),
    scrollToNodeViaDOMCoordinates({ pos, behavior = "smooth" }) {
      const resolvedPos = pos ?? editor?.state.selection.from;
      if (!editor || !resolvedPos) return;
      scrollToNodeViaDOMCoordinates(editor, resolvedPos, behavior);
    },
    setEditorValueAtCursorPosition: (content) => {
      if (editor?.state.selection) {
        insertContentAtSavedSelection(editor, content);
      }
    },
    setFocusAtPosition: (position) => {
      if (!editor || editor.isDestroyed) {
        console.error("Editor reference is not available or has been destroyed.");
        return;
      }
      try {
        const docSize = editor.state.doc.content.size;
        const safePosition = Math.max(0, Math.min(position, docSize));
        editor
          .chain()
          .insertContentAt(safePosition, [{ type: CORE_EXTENSIONS.PARAGRAPH }])
          .focus()
          .run();
      } catch (error) {
        console.error("An error occurred while setting focus at position:", error);
      }
    },
    setProviderDocument: (value) => {
      const document = provider?.document;
      if (!document) return;
      Y.applyUpdate(document, value);
    },
    undo: () => editor?.commands.undo(),
  };
};
