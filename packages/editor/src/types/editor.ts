/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { Content, Extensions, JSONContent, RawCommands } from "@tiptap/core";
import type { ReactNode } from "react";
import type { MarkType, NodeType } from "@tiptap/pm/model";
import type { Selection } from "@tiptap/pm/state";
import type { EditorProps, EditorView } from "@tiptap/pm/view";
import type { NodeViewProps as TNodeViewProps } from "@tiptap/react";
// plane imports
import type { TContextMenuItem } from "@plane/blocks/context-menu";
import type { TCustomComponentsMetaData } from "@plane/utils";
import type { TCommentAnchorTarget } from "@plane/types";
// helper types
import type { TCommentDraftAnchor, TCommentThreadLocation } from "@/helpers/comment-thread";
import type { DraftComment } from "@/plugins/draft-comment";
// extension types
import type { TTextAlign } from "@/extensions";
import type { TDocumentSource } from "@/extensions/data-block/document-url";
import type { IVisualPlacePort } from "@/extensions/data-block/place-port";
// plane editor imports
import type {
  IEditorPropsExtended,
  TExtendedEditorCommands,
  ICollaborativeDocumentEditorPropsExtended,
} from "@/types/editor-extended";
// types
import type {
  IMarking,
  TAIHandler,
  TDisplayConfig,
  TDocumentEventEmitter,
  TDocumentEventsServer,
  TEditorAsset,
  TExtensions,
  TFileHandler,
  TMentionHandler,
  TRealtimeConfig,
  TServerHandler,
  TUserDetails,
  TExtendedEditorRefApi,
  EventToPayloadMap,
} from "@/types";

export type TEditorSelectionActions = {
  /** Label for the "Comment" action; omit to hide it. */
  commentLabel?: string;
  /**
   * Called with the plain-text selection when the user picks Comment. The
   * optional `target` is present when the selection sits inside a templated
   * data block (a card, a table row, or a card field): it names the stable id
   * the anchor should point at instead of the text.
   */
  onCommentSelection?: (selection: {
    text: string;
    prefix: string;
    suffix: string;
    target?: TCommentAnchorTarget;
  }) => void;
  /**
   * Label for a second, explicit "Start a new thread here" action. Shown only
   * when the selection overlaps an existing thread (the "Comment" action opens
   * that thread instead); omitted means no such override is offered.
   */
  newThreadLabel?: string;
  /**
   * Called when the user explicitly starts a second thread on a range an open
   * thread already covers. Unlike `onCommentSelection` (which opens the
   * existing thread), this always creates a fresh draft.
   */
  onStartNewThreadSelection?: (selection: {
    text: string;
    prefix: string;
    suffix: string;
    target?: TCommentAnchorTarget;
  }) => void;
  /** Called when the reader clicks a comment-thread highlight in the body. */
  onCommentThreadClick?: (threadId: string) => void;
  /** Called when a thread is hovered/focused in the body or margin (null on leave). */
  onCommentThreadHover?: (threadId: string | null) => void;
  /**
   * Called after the pointer rests on a highlight for the hover delay, with the
   * anchor's viewport rect and every thread whose highlight overlaps the pointer
   * (so the host can draw a popover and, when several overlap, let the reader
   * pick one). Null when the pointer leaves or the delay is cancelled.
   */
  onCommentThreadHoverDetail?: (detail: { threadId: string; rect: DOMRect; threadIds: string[] } | null) => void;
  /** The thread currently open in the host's pane; its margin card is marked current. */
  activeCommentThreadId?: string | null;
  /** The thread whose margin card is expanded (the active thread). */
  expandedCommentThreadId?: string | null;
  /** Whether the host shows the margin comment gutter (cards or markers). */
  isCommentGutterVisible?: boolean;
  /**
   * Force the narrow-window fallback (a small margin marker, never a card)
   * even when the viewport has room for cards. The peek view has no margin
   * beside its description, so its markers open the sheet.
   */
  markerOnlyGutter?: boolean;
  /** Render one thread's card body inside the gutter (host owns the thread UI). */
  renderCommentCard?: (threadId: string) => ReactNode;
  /** Whether a thread id is an un-posted draft (its margin card is the draft composer). */
  isDraftCommentThread?: (threadId: string) => boolean;
  /** Accessible name of a thread's anchor/bubble (e.g. "Comment by Ada"). */
  getCommentThreadLabel?: (threadId: string) => string | undefined;
  /**
   * Called with the plain-text selection when the user picks "Ask copilot". The
   * host app captures the selection as copilot context and opens the panel.
   */
  onAskCopilot?: (selection: { text: string }) => void;
  /**
   * The "Ask copilot" row for the editor's right-click menu, already built by the
   * host (it owns the copilot and knows what is on screen). Returns `null` when
   * the host has no row to offer, and the menu then shows the clipboard rows only.
   *
   * Kept separate from `onAskCopilot`, which is the selection bubble menu's
   * button: the two entry points share one intent but not one label.
   */
  askCopilotMenuItem?: () => TContextMenuItem | null;
  /**
   * The "AI edit" row of the editor's right-click menu, already built by the
   * host around its own `onInlineEdit`: the same review dialog the selection bar
   * opens, told where the text came from. Returns `null` when the host has no
   * inline edit to offer, and the menu then shows no AI row.
   */
  aiEditMenuItem?: () => TContextMenuItem | null;
  /**
   * The one "AI" row of the right-click menu, on a surface that also carries the AI
   * dropdown. The menu reports the click back here with the text it was opened on, so
   * the host opens the dropdown on exactly that selection — one row, one dropdown,
   * two entry points.
   */
  onAiSelect?: (selection: { text: string; source: "context-menu" }) => void;
  /**
   * Bumped each time the right-click menu's AI row is chosen. The editor watches it
   * and opens its dropdown on the live selection, so the row and the AI button share
   * one dropdown without the host having to reach into the editor.
   */
  aiSelectRequests?: number;
};

export type TEditorCommands =
  | "text"
  | "h1"
  | "h2"
  | "h3"
  | "h4"
  | "h5"
  | "h6"
  | "bold"
  | "italic"
  | "underline"
  | "strikethrough"
  | "bulleted-list"
  | "numbered-list"
  | "to-do-list"
  | "quote"
  | "code"
  | "table"
  | "image"
  | "divider"
  | "link"
  | "issue-embed"
  | "text-color"
  | "background-color"
  | "text-align"
  | "callout"
  | "attachment"
  | "emoji"
  | "external-embed"
  | "data-block"
  | TExtendedEditorCommands;

export type TCommandExtraProps = {
  image: {
    savedSelection: Selection | null;
  };
  attachment: {
    savedSelection: Selection | null;
  };
  "text-color": {
    color: string | undefined;
  };
  link: {
    url: string;
    text?: string;
  };
  "background-color": {
    color: string | undefined;
  };
  "text-align": {
    alignment: TTextAlign;
  };
};

// Create a utility type that maps a command to its extra props or an empty object if none are defined
export type TCommandWithProps<T extends TEditorCommands> = T extends keyof TCommandExtraProps
  ? TCommandExtraProps[T] // If the command has extra props, include them
  : object; // Otherwise, just return the command type with no extra props

type TCommandWithPropsWithItemKey<T extends TEditorCommands> = T extends keyof TCommandExtraProps
  ? { itemKey: T } & TCommandExtraProps[T]
  : { itemKey: T };

export type TDocumentInfo = {
  characters: number;
  paragraphs: number;
  words: number;
};

export type CoreEditorRefApi = {
  blur: () => void;
  clearEditor: (emitUpdate?: boolean) => void;
  createSelectionAtCursorPosition: () => void;
  emitRealTimeUpdate: (action: TDocumentEventsServer) => void;
  executeMenuItemCommand: <T extends TEditorCommands>(props: TCommandWithPropsWithItemKey<T>) => void;
  focus: (args: Parameters<RawCommands["focus"]>[0]) => void;
  getAttributesWithExtendedMark: (
    mark: string | MarkType,
    attribute: string | NodeType | MarkType
  ) => Record<string, any> | undefined;
  getCoordsFromPos: (pos?: number) => ReturnType<EditorView["coordsAtPos"]> | undefined;
  getCurrentCursorPosition: () => number | undefined;
  getDocument: () => {
    binary: Uint8Array | null;
    html: string;
    json: JSONContent | null;
  };
  getDocumentInfo: () => TDocumentInfo;
  getHeadings: () => IMarking[];
  getMarkDown: () => string;
  /** Copy the whole document as Markdown + HTML; true only when the clipboard holds it. */
  copyMarkdownToClipboard: () => boolean;
  getSelectedText: () => string | null;
  /** The plain text of the current selection (empty string when nothing is selected). */
  getSelectedPlainText: () => string;
  /** Context (prefix/suffix) around the current selection, for anchoring a quote. */
  getSelectionContext: () => { prefix: string; suffix: string };
  /** The comment thread id under the current selection, if any. */
  getCommentThreadAtSelection: () => string | null;
  /** Whether any text or spot in the document carries this comment thread id. */
  hasCommentThread: (threadId: string) => boolean;
  /**
   * Insert a zero-width comment spot at the caret (a generated thread id when
   * none is given) and return its id plus the caret's prefix/suffix context, so
   * the host can open a thread on it. Null when a range is selected or the
   * editor has no spot node.
   */
  newCommentAtCaret: (threadId?: string) => { threadId: string; prefix: string; suffix: string } | null;
  /** Apply one comment thread's mark to the selection (a real, persisted mark). */
  setCommentThreadOnSelection: (threadId: string) => boolean;
  /** Remove one comment thread's mark from the whole document. */
  removeCommentThread: (threadId: string) => boolean;
  /** Anchor a local-only quoted-range draft on the selection (never in the document). */
  setDraftCommentOnSelection: (threadId: string) => boolean;
  /** Anchor a local-only caret-spot draft at the caret; returns its id and context, or null off a caret. */
  setDraftSpotAtCaret: (threadId: string) => { threadId: string; prefix: string; suffix: string } | null;
  /** Drop one local draft (range highlight or spot glyph). */
  removeDraftComment: (threadId: string) => boolean;
  /** Every local draft currently anchored (range or spot) with its mapped range. */
  getDraftCommentThreads: () => DraftComment[];
  /** A draft's current range and fresh quote/context, or null when the draft is gone. */
  getDraftCommentAnchor: (threadId: string) => TCommentDraftAnchor | null;
  /** Apply a persisted comment mark over an explicit range (posting a range draft). */
  setCommentMarkOnRange: (threadId: string, from: number, to: number) => boolean;
  /** Insert a persisted comment spot node at an explicit position (posting a spot draft). */
  insertCommentSpotAtPosition: (threadId: string, pos: number) => boolean;
  /** Scroll the first rendered range of a thread into view. */
  scrollToCommentThread: (threadId: string, behavior?: ScrollBehavior) => boolean;
  /** Briefly flash every rendered range of a thread. */
  flashCommentThread: (threadId: string, duration?: number) => boolean;
  /** Scroll to a thread and flash it in one call. */
  revealCommentThread: (threadId: string, behavior?: ScrollBehavior) => boolean;
  /** Drop the highlight on resolved threads; returns the number of marks restyled. */
  setResolvedCommentThreads: (threadIds: string[]) => number;
  /** ProseMirror position of each rendered thread's first mark or spot, for document order. */
  getCommentThreadPositions?: () => Record<string, number>;
  /** Mark one thread's range/spot active (hover/focus sync with the margin and pane). */
  setActiveCommentThread: (threadId: string | null) => void;
  /** Give rendered marks/spots per-thread accessible labels. */
  setCommentThreadAriaLabels: (labels: Record<string, string>) => void;
  /** Every rendered thread with its enclosing section/block, for the count badge. */
  getCommentThreadLocations: () => TCommentThreadLocation[];
  /** The plain text of the whole document (mark text included). */
  getDocumentText: () => string;
  insertText: (contentHTML: string, insertOnNextLine?: boolean) => void;
  /**
   * Insert a copilot section block at the cursor. The block keeps its template
   * key so it can be regenerated later; the editor decides how to parse the
   * generated HTML into block nodes.
   */
  insertAISectionBlock: (props: {
    sectionKey: string;
    name: string;
    version: string;
    contentHTML?: string;
    layout: "task" | "module" | "page";
  }) => void;
  /**
   * Insert several copilot section blocks at once, in order (the correct way to
   * add a template — inserting one at a time nests them into each other).
   */
  insertAISectionBlocks: (
    blocks: Array<{
      sectionKey: string;
      name: string;
      version: string;
      contentHTML?: string;
      layout: "task" | "module" | "page";
    }>
  ) => void;
  /**
   * Insert template sections as `templateSection` nodes: a heading plus an empty
   * body carrying only the template id and section id. Used by Pages, so a page
   * and a work item share one document shape.
   */
  insertTemplateSections: (sections: Array<{ templateId: string; sectionId: string; heading: string }>) => void;
  /** Replace the whole document content with the given HTML. */
  insertContent: (html: string) => void;
  isAnyDropbarOpen: () => boolean;
  isEditorReadyToDiscard: () => boolean;
  isMenuItemActive: <T extends TEditorCommands>(props: TCommandWithPropsWithItemKey<T>) => boolean;
  listenToRealTimeUpdate: () => TDocumentEventEmitter | undefined;
  onDocumentInfoChange: (callback: (documentInfo: TDocumentInfo) => void) => () => void;
  onHeadingChange: (callback: (headings: IMarking[]) => void) => () => void;
  onStateChange: (callback: () => void) => () => void;
  redo: () => void;
  scrollSummary: (marking: IMarking) => void;

  scrollToNodeViaDOMCoordinates: ({ pos, behavior }: { pos?: number; behavior?: ScrollBehavior }) => void;
  setEditorValue: (content: string, emitUpdate?: boolean) => void;
  setEditorValueAtCursorPosition: (content: string) => void;
  setFocusAtPosition: (position: number) => void;
  setProviderDocument: (value: Uint8Array) => void;
  undo: () => void;
};

export type EditorRefApi = CoreEditorRefApi & TExtendedEditorRefApi;

export type EditorTitleRefApi = EditorRefApi;

// editor props
export type IEditorProps = {
  aiHandler?: TAIHandler;
  autofocus?: boolean;
  bubbleMenuEnabled?: boolean;
  containerClassName?: string;
  /**
   * Optional actions shown in the text-selection bubble menu (Comment, Copy
   * link). When omitted, neither action is rendered.
   */
  selectionActions?: TEditorSelectionActions;
  displayConfig?: TDisplayConfig;
  disabledExtensions: TExtensions[];
  /**
   * The workspace and project this editor is showing. An HTML data block whose
   * document is too large to store inline keeps a reference to a Vault file, and
   * this is what resolves it to the served document URL. Omit it in a surface
   * with no project: inline documents render regardless, and a block that holds
   * only a reference says it cannot be loaded rather than showing a blank frame.
   */
  documentSource?: TDocumentSource;
  /**
   * How the app places an HTML block's document elsewhere — into another work
   * item, a new page, or the Vault. The editor cannot write by itself, so the
   * app supplies this; without it a block shows no Place action.
   */
  visualPlace?: IVisualPlacePort;
  editable: boolean;
  editorClassName?: string;
  editorProps?: EditorProps;
  /**
   * Keep the selection a right click was made on, so a menu drawn over the editor can act on it.
   * Set by the surfaces whose right click opens Plane's own menu; see {@link CoreEditorProps}.
   */
  keepSelectionOnContextMenu?: boolean;
  extensions?: Extensions;
  flaggedExtensions: TExtensions[];
  fileHandler: TFileHandler;
  forwardedRef?: React.MutableRefObject<EditorRefApi | null>;
  getEditorMetaData: (htmlContent: string) => TCustomComponentsMetaData;
  handleEditorReady?: (value: boolean) => void;
  id: string;
  initialValue: string;
  isTouchDevice?: boolean;
  mentionHandler: TMentionHandler;
  onAssetChange?: (assets: TEditorAsset[]) => void;
  onEditorFocus?: () => void;
  onChange?: (json: object, html: string, options?: { isMigrationUpdate?: boolean }) => void;
  onEnterKeyPress?: (e?: any) => void;
  onTransaction?: () => void;
  placeholder?: string | ((isFocused: boolean, value: string) => string);
  showPlaceholderOnEmpty?: boolean;
  tabIndex?: number;
  value?: string | null;
  extendedEditorProps: IEditorPropsExtended;
  workItemIdentifier?: string | null;
};

export type ILiteTextEditorProps = IEditorProps;

export type IRichTextEditorProps = IEditorProps & {
  dragDropEnabled?: boolean;
};

export type ICollaborativeDocumentEditorProps = Omit<IEditorProps, "initialValue" | "onEnterKeyPress" | "value"> & {
  aiHandler?: TAIHandler;
  documentLoaderClassName?: string;
  dragDropEnabled?: boolean;
  editable: boolean;
  realtimeConfig: TRealtimeConfig;
  serverHandler?: TServerHandler;
  user: TUserDetails;
  extendedDocumentEditorProps?: ICollaborativeDocumentEditorPropsExtended;
  updatePageProperties?: <T extends keyof EventToPayloadMap>(
    pageIds: string | string[],
    actionType: T,
    data: EventToPayloadMap[T],
    performAction?: boolean
  ) => void;
  pageRestorationInProgress?: boolean;
  titleRef?: React.MutableRefObject<EditorTitleRefApi | null>;
  isFetchingFallbackBinary?: boolean;
  /** Whether the document failed to load: its error is shown in place of the editor. */
};

export type IDocumentEditorProps = Omit<IEditorProps, "initialValue" | "onEnterKeyPress" | "value"> & {
  aiHandler?: TAIHandler;
  user?: TUserDetails;
  value: Content;
};

export type EditorEvents = {
  beforeCreate: never;
  create: never;
  update: never;
  selectionUpdate: never;
  transaction: never;
  focus: never;
  blur: never;
  destroy: never;
  ready: { height: number };
};

export type NodeViewProps = TNodeViewProps;
