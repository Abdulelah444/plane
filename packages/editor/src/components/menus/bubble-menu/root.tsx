/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { isNodeSelection } from "@tiptap/core";
import type { Editor } from "@tiptap/core";
import { PluginKey } from "@tiptap/pm/state";
import { useEditorState } from "@tiptap/react";
import { BubbleMenu } from "@tiptap/react/menus";
import type { BubbleMenuProps } from "@tiptap/react/menus";
import { useCallback, useEffect, useMemo, useState, useRef } from "react";
// plane imports
import { Icon } from "@makeplane/propel/components/icon";
import { AiStar1Outline, ChatOutline } from "@makeplane/propel/icons";
import { Toolbar, ToolbarButton, ToolbarGroup, ToolbarSeparator } from "@makeplane/propel/elements/toolbar";
// components
import type { EditorMenuItem } from "@/components/menus";
import {
  BackgroundColorItem,
  BoldItem,
  BubbleMenuColorSelector,
  BubbleMenuNodeSelector,
  CodeItem,
  ItalicItem,
  StrikeThroughItem,
  TextAlignItem,
  TextColorItem,
  UnderLineItem,
} from "@/components/menus";
// constants
import { COLORS_LIST } from "@/constants/common";
import { CORE_EXTENSIONS } from "@/constants/extension";
// extensions
import { isCellSelection } from "@/extensions/table/table/utilities/helpers";
// helpers
import { getSelectedPlainText, getSelectionContext, getCommentTargetAtSelection } from "@/helpers/comment-thread";
// types
import type { IEditorPropsExtended, TAIHandler, TEditorCommands, TEditorSelectionActions, TExtensions } from "@/types";
// local imports
import { TextAlignmentSelector } from "./alignment-selector";
import { BubbleMenuLinkSelector } from "./link-selector";

// Explicit so the drag handler can address the plugin; BubbleMenu otherwise generates a unique key.
const bubbleMenuPluginKey = new PluginKey("editorBubbleMenu");

// The inline AI actions shown in the selection bubble menu. Each maps to a task
// key the backend understands; ``tone``/``translate`` carry an extra target.
const INLINE_EDIT_ACTIONS: {
  key: string;
  label: string;
  task: string;
  icon: React.ComponentType<React.SVGProps<SVGSVGElement>>;
  extra?: { tone?: string; language?: string };
}[] = [
  { key: "improve", label: "Improve", task: "improve", icon: AiStar1Outline },
  { key: "shorten", label: "Shorten", task: "shorten", icon: AiStar1Outline },
  { key: "lengthen", label: "Lengthen", task: "lengthen", icon: AiStar1Outline },
  { key: "fix", label: "Fix spelling & grammar", task: "fix", icon: AiStar1Outline },
  { key: "tone", label: "Change tone", task: "tone", icon: AiStar1Outline, extra: { tone: "professional" } },
  { key: "translate", label: "Translate", task: "translate", icon: AiStar1Outline, extra: { language: "English" } },
  { key: "summarise", label: "Summarise", task: "summarise", icon: AiStar1Outline },
];

type EditorBubbleMenuProps = Omit<BubbleMenuProps, "children">;

export type EditorStateType = {
  code: boolean;
  bold: boolean;
  italic: boolean;
  underline: boolean;
  strikethrough: boolean;
  left: boolean;
  right: boolean;
  center: boolean;
  color:
    | {
        key: string;
        label: string;
        textColor: string;
        backgroundColor: string;
      }
    | undefined;
  backgroundColor:
    | {
        key: string;
        label: string;
        textColor: string;
        backgroundColor: string;
      }
    | undefined;
};

type Props = {
  disabledExtensions: TExtensions[];
  editor: Editor;
  extendedEditorProps: IEditorPropsExtended;
  flaggedExtensions: TExtensions[];
  selectionActions?: TEditorSelectionActions;
  /** The host app's streaming inline-edit handler, for the selection AI menu. */
  onInlineEdit?: TAIHandler["onInlineEdit"];
};

export function EditorBubbleMenu(props: Props) {
  const { editor, selectionActions, onInlineEdit } = props;
  // states
  const [isSelecting, setIsSelecting] = useState(false);
  // refs
  const menuRef = useRef<HTMLDivElement>(null);
  // read by the plugin's shouldShow, which outlives a render
  const isSelectingRef = useRef(false);
  const hideTimerRef = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => () => clearTimeout(hideTimerRef.current), [editor]);

  const formattingItems = {
    code: CodeItem(editor),
    bold: BoldItem(editor),
    italic: ItalicItem(editor),
    underline: UnderLineItem(editor),
    strikethrough: StrikeThroughItem(editor),
    "text-align": TextAlignItem(editor),
  } satisfies {
    [K in TEditorCommands]?: EditorMenuItem<K>;
  };

  const editorState: EditorStateType = useEditorState({
    editor,
    selector: ({ editor: currentEditor }) => ({
      code: formattingItems.code.isActive(),
      bold: formattingItems.bold.isActive(),
      italic: formattingItems.italic.isActive(),
      underline: formattingItems.underline.isActive(),
      strikethrough: formattingItems.strikethrough.isActive(),
      left: formattingItems["text-align"].isActive({ alignment: "left" }),
      right: formattingItems["text-align"].isActive({ alignment: "right" }),
      center: formattingItems["text-align"].isActive({ alignment: "center" }),
      color: COLORS_LIST.find((c) => TextColorItem(currentEditor).isActive({ color: c.key })),
      backgroundColor: COLORS_LIST.find((c) => BackgroundColorItem(currentEditor).isActive({ color: c.key })),
    }),
  });

  const basicFormattingOptions = editorState.code
    ? [formattingItems.code]
    : [formattingItems.bold, formattingItems.italic, formattingItems.underline, formattingItems.strikethrough];

  const canShowBubbleMenu = useCallback(() => {
    const { selection } = editor.state;
    const { empty } = selection;

    if (
      empty ||
      !editor.isEditable ||
      editor.isActive(CORE_EXTENSIONS.IMAGE) ||
      editor.isActive(CORE_EXTENSIONS.CUSTOM_IMAGE) ||
      isNodeSelection(selection) ||
      isCellSelection(selection) ||
      isSelectingRef.current
    ) {
      return false;
    }
    return true;
  }, [editor]);

  const handleCommentSelection = useCallback(() => {
    if (!selectionActions?.onCommentSelection) return;
    const text = getSelectedPlainText(editor);
    if (!text.trim()) return;
    const { prefix, suffix } = getSelectionContext(editor);
    const target = getCommentTargetAtSelection(editor);
    selectionActions.onCommentSelection(target ? { text, prefix, suffix, target } : { text, prefix, suffix });
  }, [editor, selectionActions]);

  // Inline AI edits on the selection: Improve, Shorten, Lengthen, Fix spelling
  // & grammar, Change tone, Translate, Summarise. Each streams a draft through
  // the host app's handler and replaces the selection with the accepted result.
  const [aiBusy, setAiBusy] = useState(false);
  const handleInlineEdit = useCallback(
    async (task: string, extra?: { tone?: string; language?: string }) => {
      if (!onInlineEdit || aiBusy) return;
      const selection = getSelectedPlainText(editor);
      if (!selection.trim()) return;
      // Capture the range now: the draft dialog is async, so the selection may
      // have collapsed by the time the user accepts; restoring it makes the
      // accepted text replace exactly what was selected.
      const range = { from: editor.state.selection.from, to: editor.state.selection.to };
      setAiBusy(true);
      try {
        const html = await onInlineEdit({
          task,
          selection,
          document: editor.getText(),
          tone: extra?.tone,
          language: extra?.language,
        });
        if (html) {
          editor.chain().focus().deleteRange(range).insertContentAt(Math.min(range.from, range.to), html).run();
        }
      } finally {
        setAiBusy(false);
      }
    },
    [editor, onInlineEdit, aiBusy]
  );

  const showInlineEditActions = Boolean(onInlineEdit);
  const showSelectionActions = Boolean(selectionActions?.onCommentSelection);
  const showAskCopilot = Boolean(selectionActions?.onAskCopilot);

  const handleAskCopilot = useCallback(() => {
    if (!selectionActions?.onAskCopilot) return;
    const text = getSelectedPlainText(editor);
    if (!text.trim()) return;
    selectionActions.onAskCopilot({ text });
  }, [editor, selectionActions]);

  // memoized: BubbleMenu re-sends its options to the plugin whenever this object changes
  const options: EditorBubbleMenuProps["options"] = useMemo(
    () => ({
      placement: "top",
      offset: 8,
      onShow: () => {
        clearTimeout(hideTimerRef.current);
        if (editor.isDestroyed) return;
        if (editor.storage.link) {
          editor.storage.link.isBubbleMenuOpen = true;
        }
        editor.commands.addActiveDropbarExtension("bubble-menu");
      },
      onHide: () => {
        if (editor.isDestroyed) return;
        if (editor.storage.link) {
          editor.storage.link.isBubbleMenuOpen = false;
        }
        clearTimeout(hideTimerRef.current);
        hideTimerRef.current = setTimeout(() => {
          if (editor.isDestroyed) return;
          editor.commands.removeActiveDropbarExtension("bubble-menu");
        }, 0);
      },
    }),
    [editor]
  );

  useEffect(() => {
    const doc = editor.view.dom.ownerDocument;
    let showFrame: number | undefined;

    const clearDragListeners = () => {
      doc.removeEventListener("mousemove", handleMouseMove);
      doc.removeEventListener("mouseup", handleMouseUp);
    };
    function handleMouseMove() {
      if (!editor.isDestroyed && !editor.state.selection.empty) {
        isSelectingRef.current = true;
        setIsSelecting(true);
        doc.removeEventListener("mousemove", handleMouseMove);
      }
    }
    function handleMouseUp() {
      const wasSelecting = isSelectingRef.current;
      isSelectingRef.current = false;
      setIsSelecting(false);
      clearDragListeners();
      if (!wasSelecting) return;
      // The selection may stop changing before mouseup, and v3 only re-evaluates on a selection or doc change,
      // so show explicitly once React has restored the menu DOM.
      showFrame = requestAnimationFrame(() => {
        if (!editor.isDestroyed && canShowBubbleMenu()) {
          editor.view.dispatch(editor.state.tr.setMeta(bubbleMenuPluginKey, "show"));
        }
      });
    }
    function handleMouseDown(e: MouseEvent) {
      const target = e.target as HTMLElement;
      // Portal controls and selections in other editors must not start this editor's drag lifecycle.
      if (e.button !== 0 || !editor.view.dom.contains(target) || menuRef.current?.contains(target)) return;
      cancelAnimationFrame(showFrame ?? 0);
      clearDragListeners();
      doc.addEventListener("mousemove", handleMouseMove);
      doc.addEventListener("mouseup", handleMouseUp);
    }

    doc.addEventListener("mousedown", handleMouseDown);
    return () => {
      doc.removeEventListener("mousedown", handleMouseDown);
      clearDragListeners();
      cancelAnimationFrame(showFrame ?? 0);
      isSelectingRef.current = false;
    };
  }, [editor, canShowBubbleMenu]);

  return (
    <BubbleMenu
      editor={editor}
      pluginKey={bubbleMenuPluginKey}
      shouldShow={canShowBubbleMenu}
      options={options}
      style={{ zIndex: 9, transition: "transform 0.15s ease-out" }}
    >
      {!isSelecting && (
        <div ref={menuRef} className="horizontal-scrollbar scrollbar-xs flex overflow-x-scroll">
          <Toolbar size="sm" elevation="raised" role="group" aria-label="Formatting toolbar">
            <div className="h-(--control-height-sm) px-2">
              <BubbleMenuNodeSelector editor={editor} />
            </div>
            {!editorState.code && (
              <>
                <ToolbarSeparator aria-hidden="true" />
                <div className="h-(--control-height-sm) px-2">
                  <BubbleMenuLinkSelector editor={editor} />
                </div>
              </>
            )}
            {!editorState.code && (
              <>
                <ToolbarSeparator aria-hidden="true" />
                <div className="h-(--control-height-sm) px-2">
                  <BubbleMenuColorSelector editor={editor} editorState={editorState} />
                </div>
              </>
            )}
            <ToolbarSeparator aria-hidden="true" />
            <ToolbarGroup role="group" aria-label="Text formatting">
              {basicFormattingOptions.map((item) => (
                <ToolbarButton
                  key={item.key}
                  type="button"
                  size="sm"
                  labeled={false}
                  aria-label={item.name}
                  aria-pressed={editorState[item.key]}
                  data-pressed={editorState[item.key] ? "" : undefined}
                  onClick={(e) => {
                    item.command();
                    e.stopPropagation();
                  }}
                >
                  <Icon icon={item.icon} />
                </ToolbarButton>
              ))}
            </ToolbarGroup>
            {!editorState.code && <ToolbarSeparator aria-hidden="true" />}
            <TextAlignmentSelector editor={editor} editorState={editorState} />
            {showSelectionActions && (
              <>
                <ToolbarSeparator aria-hidden="true" />
                <ToolbarGroup role="group" aria-label="Selection actions">
                  {selectionActions?.onCommentSelection && (
                    <ToolbarButton
                      type="button"
                      size="sm"
                      labeled={false}
                      aria-label={selectionActions.commentLabel ?? "Comment"}
                      data-testid="editor-selection-comment"
                      onClick={(e) => {
                        e.stopPropagation();
                        handleCommentSelection();
                      }}
                    >
                      <Icon icon={ChatOutline} />
                    </ToolbarButton>
                  )}
                  {showAskCopilot && (
                    <ToolbarButton
                      type="button"
                      size="sm"
                      labeled={false}
                      aria-label="Ask copilot"
                      data-testid="editor-selection-ask-copilot"
                      onClick={(e) => {
                        e.stopPropagation();
                        handleAskCopilot();
                      }}
                    >
                      <Icon icon={AiStar1Outline} />
                    </ToolbarButton>
                  )}
                </ToolbarGroup>
              </>
            )}
            {showInlineEditActions && (
              <>
                <ToolbarSeparator aria-hidden="true" />
                <ToolbarGroup role="group" aria-label="AI actions">
                  {INLINE_EDIT_ACTIONS.map((action) => (
                    <ToolbarButton
                      key={action.key}
                      type="button"
                      size="sm"
                      labeled={false}
                      aria-label={action.label}
                      disabled={aiBusy}
                      data-testid={`editor-selection-ai-${action.key}`}
                      onClick={(e) => {
                        e.stopPropagation();
                        void handleInlineEdit(action.task, action.extra);
                      }}
                    >
                      <Icon icon={action.icon} />
                    </ToolbarButton>
                  ))}
                </ToolbarGroup>
              </>
            )}
          </Toolbar>
        </div>
      )}
    </BubbleMenu>
  );
}
