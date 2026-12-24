/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { isNodeSelection } from "@tiptap/core";
import type { Editor } from "@tiptap/core";
import { PluginKey } from "@tiptap/pm/state";
import { useEditorState } from "@tiptap/react";
import { useCallback, useEffect, useState, useRef } from "react";
// plane imports
import { Icon } from "@makeplane/propel/components/icon";
import { ChatOutline } from "@makeplane/propel/icons";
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
import { SelectionAIFloatingEntry, SelectionAIMenu, useSelectionSuggestions } from "./selection-ai-menu";
import {
  FloatingSurface,
  isNearWindow,
  LAYER,
  selectionRect,
  selectionReference,
  useFloatingSurface,
} from "./floating-surface";

// Explicit so the drag handler can address the plugin; BubbleMenu otherwise generates a unique key.
const bubbleMenuPluginKey = new PluginKey("editorBubbleMenu");

/** Below this width the AI dropdown opens as a bottom sheet, like the phone's own menus. */
const PHONE_MAX_WIDTH = 640;

const isPhoneWidth = (): boolean =>
  typeof window !== "undefined" && window.matchMedia(`(max-width: ${PHONE_MAX_WIDTH}px)`).matches;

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
  /** The host's AI dropdown wiring (facts, endpoints, actions) for the selection. */
  selectionAI?: TAIHandler["selectionAI"];
};

export function EditorBubbleMenu(props: Props) {
  const { editor, selectionActions, onInlineEdit, selectionAI } = props;
  // states
  const [isSelecting, setIsSelecting] = useState(false);
  /** Whether the selection bar is showing, and the selection it is showing next to. */
  const [bar, setBar] = useState<{ open: boolean; reference: ReturnType<typeof selectionReference> } | null>(null);
  // refs
  const menuRef = useRef<HTMLDivElement>(null);
  const toolbarRef = useRef<HTMLDivElement | null>(null);
  // read by the drag lifecycle, which outlives a render
  const isSelectingRef = useRef(false);
  const hideTimerRef = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => () => clearTimeout(hideTimerRef.current), [editor]);
  /** The last "the bar may show" answer, readable by the drag lifecycle without a render. */
  const mayShowRef = useRef(false);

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
      isCellSelection(selection)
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

  // The one AI entry point: a single button that opens the suggestion dropdown. The row of
  // fixed sparkle actions this replaced lives under the dropdown's "More".
  const selectionAIController = useSelectionSuggestions({
    editor,
    selectionActionHooks: selectionActions,
    onInlineEdit,
    selectionAI,
  });

  /**
   * Whether this editor's selection has already been registered as showing the bar. A
   * transaction cannot tell us apart from a repeat of itself, only this can.
   */
  const declaredRef = useRef(false);
  const declareBar = useCallback(
    (showing: boolean) => {
      if (editor.isDestroyed || declaredRef.current === showing) return;
      declaredRef.current = showing;
      if (editor.storage.link) editor.storage.link.isBubbleMenuOpen = showing;
      if (showing) editor.commands.addActiveDropbarExtension("bubble-menu");
      else editor.commands.removeActiveDropbarExtension("bubble-menu");
    },
    [editor]
  );

  /**
   * Show or hide the bar around a selection.
   *
   * The bar follows the selection itself (its rectangle is the floating reference), so it
   * stays put while the text moves and closes once the selection scrolls out of view. A
   * drag only *waits* the bar; it never refuses a selection the person has finished.
   */
  const syncBar = useCallback(() => {
    if (editor.isDestroyed) return;
    mayShowRef.current = canShowBubbleMenu();
    if (isSelectingRef.current || !mayShowRef.current) {
      setBar((previous) => (previous ? { ...previous, open: false } : { open: false, reference: null }));
      declareBar(false);
      return;
    }
    clearTimeout(hideTimerRef.current);
    declareBar(true);
    // A selection part-way off screen keeps its bar: floating-ui shifts it to the nearest
    // edge, so a selection whose text is still on screen has its actions in reach. Only
    // text that has left the window entirely drops the bar — an anchor nobody can see would
    // be a menu floating over unrelated content.
    const rect = selectionRect(editor);
    setBar({ open: Boolean(rect && isNearWindow(rect)), reference: selectionReference(editor) });
  }, [editor, canShowBubbleMenu, declareBar]);

  useEffect(() => {
    syncBar();
    editor.on("selectionUpdate", syncBar);
    editor.on("update", syncBar);
    editor.on("focus", syncBar);
    return () => {
      editor.off("selectionUpdate", syncBar);
      editor.off("update", syncBar);
      editor.off("focus", syncBar);
    };
  }, [editor, syncBar]);

  const { position: toolbarPosition, setFloating } = useFloatingSurface({
    open: Boolean(bar?.open),
    reference: bar?.reference ?? null,
    placement: "top",
    gap: 8,
  });

  useEffect(() => {
    const doc = editor.view.dom.ownerDocument;
    let showFrame: ReturnType<typeof setTimeout> | undefined;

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
      // A selection made by hand may land on exactly the text that was selected before, so
      // no selectionUpdate fires and a hidden bar would stay hidden. mouseup is the gesture
      // that ends a selection: whatever the editor says afterwards, look again.
      showFrame = setTimeout(() => {
        if (editor.isDestroyed) return;
        editor.view.dispatch(editor.state.tr.setMeta(bubbleMenuPluginKey, "show"));
        syncBar();
      }, 20);
    }
    function handleMouseDown(e: MouseEvent) {
      const target = e.target as HTMLElement;
      // The portalled bar and dropdown are not inside the editor: a click in them is not a
      // new selection, and must not start (or hide) this editor's drag lifecycle.
      if (
        e.button !== 0 ||
        !editor.view.dom.contains(target) ||
        menuRef.current?.contains(target) ||
        toolbarRef.current?.contains(target) ||
        target.closest('[data-testid="selection-ai-dropdown"]')
      ) {
        return;
      }
      clearTimeout(showFrame);
      clearDragListeners();
      doc.addEventListener("mousemove", handleMouseMove);
      doc.addEventListener("mouseup", handleMouseUp);
    }

    doc.addEventListener("mousedown", handleMouseDown);
    return () => {
      doc.removeEventListener("mousedown", handleMouseDown);
      clearDragListeners();
      clearTimeout(showFrame);
      isSelectingRef.current = false;
    };
  }, [editor, syncBar]);

  return (
    <>
      <FloatingSurface
        open={Boolean(bar?.open)}
        setFloating={(element) => {
          toolbarRef.current = element as HTMLDivElement | null;
          setFloating(element);
        }}
        layer={LAYER.editorFloat}
        position={toolbarPosition}
        className="flex"
        testId="editor-selection-toolbar-wrapper"
      >
        {/* The bar never clips and is never clipped: it is portalled to the body, positioned
          against the selection by floating-ui, and only hidden from view during a drag. A
          drag in progress is the one moment React may not re-render under the pointer. */}
        <div
          ref={menuRef}
          className="horizontal-scrollbar scrollbar-xs flex overflow-x-auto rounded-lg border border-subtle bg-layer-2 shadow-overlay-100"
          style={isSelecting ? { visibility: "hidden", pointerEvents: "none" } : undefined}
          aria-hidden={isSelecting ? true : undefined}
        >
          <Toolbar size="sm" elevation="flat" role="group" aria-label="Formatting toolbar">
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
            {selectionActions?.onCommentSelection && (
              <>
                <ToolbarSeparator aria-hidden="true" />
                <ToolbarGroup role="group" aria-label="Selection actions">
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
                </ToolbarGroup>
              </>
            )}
            {selectionAIController.enabled && (
              <>
                <ToolbarSeparator aria-hidden="true" />
                <span data-testid="editor-selection-ai-slot" aria-label="AI">
                  <SelectionAIMenu
                    controller={selectionAIController}
                    shortcutLabel={isPhoneWidth() ? undefined : "⌘J"}
                  />
                </span>
              </>
            )}
          </Toolbar>
        </div>
      </FloatingSurface>
      {/* Outside the bar, so it is reachable when the bar is not: a phone, a block target.
        It portals itself, on the bar's own layer. */}
      <SelectionAIFloatingEntry controller={selectionAIController} isPhone={isPhoneWidth()} />
      {/* The dropdown, mounted beside the bar (not inside it): a phone has no bar to open it
          from, and a block target gives the bar nothing to anchor to. */}
      <SelectionAIMenu controller={selectionAIController} shortcutLabel={isPhoneWidth() ? undefined : "⌘J"} />
    </>
  );
}
