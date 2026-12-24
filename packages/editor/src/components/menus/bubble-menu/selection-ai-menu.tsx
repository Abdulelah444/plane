/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { Editor } from "@tiptap/react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
// plane imports
import { cn } from "@plane/utils";
import { AiStar1Outline } from "@makeplane/propel/icons";
import { Icon } from "@makeplane/propel/components/icon";
import { ToolbarButton, ToolbarGroup } from "@makeplane/propel/elements/toolbar";
// helpers
import { getSelectedPlainText } from "@/helpers/comment-thread";
import { readSelectionContext } from "@/helpers/selection-context";
import type {
  TSelectionSuggestionRow,
  TSelectionSuggestion,
  TSelectionTextKind,
} from "@/helpers/selection-suggestions";
import {
  LEGACY_SELECTION_ACTIONS,
  selectionInsightKey,
  selectionSuggestionsCacheKey,
  SELECTION_STILL_MS,
} from "@/helpers/selection-suggestions";
// types
import type { TAIHandler, TEditorSelectionActions } from "@/types";
import { PHONE_QUERY, SELECTION_AI_SHORTCUT_KEY } from "@/helpers/selection-suggestions";
// local imports
import { SelectionAIDropdown } from "./selection-ai-dropdown";
import { FloatingSheet, FloatingSurface, LAYER, selectionReference, useFloatingSurface } from "./floating-surface";

/** One answer for one selection of one document version. */
type TAnswer = {
  key: string;
  instant: TSelectionSuggestion[];
  inferred: TSelectionSuggestion[];
  isStreaming: boolean;
  reason?: string;
  /** The text kind and section key the answer was produced for (ranking hints). */
  textKind?: TSelectionTextKind;
  sectionKey?: string;
};

const EMPTY: TAnswer = { key: "", instant: [], inferred: [], isStreaming: false };

/**
 * The block targets a selection can resolve to. The bubble menu cannot anchor to these
 * (they hold no text of their own in the document), so the dropdown also offers itself
 * off the anchor bar.
 */
const BLOCK_TARGET_NODES = new Set(["table", "tableRow", "tableCell", "tableHeader", "dataBlock", "templateSection"]);

/** A stable id for a suggestion, from its kind and label (never its position). */
const suggestionId = (suggestion: { kind: string; label: string }): string =>
  `${suggestion.kind}:${suggestion.label.toLowerCase()}`;

type Params = {
  editor: Editor;
  /** The host's selection-action hooks, including its AI-row request counter. */
  selectionActionHooks?: TEditorSelectionActions;
  selectionActions?: TEditorSelectionActions;
  onInlineEdit?: TAIHandler["onInlineEdit"];
  selectionAI?: TAIHandler["selectionAI"];
};

/**
 * The live suggestion list for the current selection.
 *
 * Timing is the whole point, so it is three separate rules:
 *
 * 1. Opening shows what is already known — the instant rows, or a cached answer —
 *    before anything is fetched. The list is never empty and nothing spins.
 * 2. The inferred request goes out once the selection has been still for 400 ms,
 *    whether or not the dropdown is open, and streams in behind it. A selection
 *    that moves cancels the timer, so nothing is sent for a passing highlight.
 * 3. An answer is cached by (document version, selection), so reopening the same
 *    selection in the same document never asks the model again.
 */
export function useSelectionSuggestions(params: Params) {
  const { editor, selectionActionHooks, onInlineEdit, selectionAI } = params;
  // states
  const [menu, setMenu] = useState<{
    key: string;
    selection: string;
    location?: string;
    isOpen: boolean;
    sheet: boolean;
  }>({ key: "", selection: "", isOpen: false, sheet: false });
  const [answer, setAnswer] = useState<TAnswer>(EMPTY);
  /** Every selection that has already asked the model for this document version. */
  const [, setAsked] = useState<Set<string>>(() => new Set());
  /** Re-renders when a pick is learned, so the ranking can follow it at once. */
  const [learned, setLearned] = useState(0);
  // refs
  const cacheRef = useRef(new Map<string, TAnswer>());
  /**
   * What this person has chosen for a selection like this before. Kept per document title
   * in local storage, so a selection that was answered by the rules (a table cell, a code
   * block) still offers the same action first next time — without a second model call.
   * Only the selection and the kinds picked are stored, never the suggestions' text.
   */
  const learnedKey = `plane.selection-ai.picks:${selectionAI?.documentInfo?.title ?? ""}`;
  const learnedRef = useRef<Record<string, TSelectionSuggestion["kind"][]>>({});
  /** The last list an answer produced for a selection, kept for a later failure. */
  const keptSuggestionsRef = useRef(new Map<string, TSelectionSuggestion[]>());
  const inFlightRef = useRef(new Map<string, AbortController>());
  const stillTimerRef = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  // Read what this document has taught before (a storage read, so effects are fine here).
  useEffect(() => {
    if (typeof window === "undefined") return;
    try {
      learnedRef.current = JSON.parse(window.localStorage.getItem(learnedKey) ?? "{}") as Record<
        string,
        TSelectionSuggestion["kind"][]
      >;
    } catch {
      learnedRef.current = {};
    }
  }, [learnedKey]);

  const enabled = Boolean(selectionAI?.port) && selectionAI?.suggestionsEnabled !== false;

  /** One line saying where the selection sits, for the dropdown's header. */
  const describeLocation = useCallback(
    (selection: string): string | undefined => {
      const context = readSelectionContext(editor, selection);
      const parts = [
        context.section_heading,
        context.card_label,
        context.row_label,
        context.card_field,
        context.column_label ? `${context.column_label} column` : undefined,
      ].filter(Boolean);
      return parts.length > 0 ? parts.join(" · ") : undefined;
    },
    [editor]
  );

  /** The current selection and its cache key, or null when nothing is selected. */
  const currentSelection = useCallback((): { key: string; selection: string } | null => {
    const selection = getSelectedPlainText(editor).trim();
    if (!selection) return null;
    const key = selectionSuggestionsCacheKey({
      selection,
      title: selectionAI?.documentInfo?.title ?? "",
      omit: "",
    });
    return { key, selection };
  }, [editor, selectionAI]);

  /** Ask the app for suggestions; the cache answers without a request. */
  const start = useCallback(
    (key: string, selection: string) => {
      if (!selectionAI?.port) return;
      const cached = cacheRef.current.get(key);
      if (cached) {
        setAnswer(cached);
        return;
      }
      if (inFlightRef.current.has(key)) return;

      const context = readSelectionContext(editor, selection);
      const controller = new AbortController();
      inFlightRef.current.set(key, controller);
      setAnswer({ ...EMPTY, key, isStreaming: true });

      void selectionAI.port
        .request({
          selection,
          context: { ...context, ...selectionAI.documentInfo },
          signal: controller.signal,
          // What this device kept for this same selection from an earlier answer.
          cached: keptSuggestionsRef.current.get(key),
          onPartial: (reply) => {
            if (controller.signal.aborted) return;
            setAnswer({
              key,
              instant: reply.instant,
              inferred: reply.inferred,
              isStreaming: true,
              reason: reply.reason,
              textKind: context.text_kind,
              sectionKey: context.section_key,
            });
          },
        })
        .then((reply) => {
          if (controller.signal.aborted) throw new Error("aborted");
          const complete: TAnswer = {
            key,
            instant: reply.instant,
            inferred: reply.inferred,
            isStreaming: false,
            reason: reply.reason,
            textKind: context.text_kind,
            sectionKey: context.section_key,
          };
          cacheRef.current.set(key, complete);
          keptSuggestionsRef.current.set(key, [...complete.instant, ...complete.inferred].slice(0, 5));
          setAnswer(complete);
          return complete;
        })
        .catch(() => {
          // A failed (or cancelled) request leaves the instant rows and the text box in place.
          if (controller.signal.aborted) return undefined;
          setAnswer((previous) => (previous.key === key ? { ...previous, isStreaming: false } : previous));
          return undefined;
        })
        .finally(() => {
          inFlightRef.current.delete(key);
        });
    },
    [editor, selectionAI]
  );

  // The stillness timer: (re)started whenever the selection changes.
  useEffect(() => {
    if (!enabled) return;
    const restart = () => {
      clearTimeout(stillTimerRef.current);
      const current = currentSelection();
      if (!current) return;
      const cached = cacheRef.current.get(current.key);
      if (cached) {
        // A cached answer is free: show it without waiting for the timer.
        setAnswer(cached);
        return;
      }
      stillTimerRef.current = setTimeout(() => {
        // One request per selection per document version, however often it comes back.
        setAsked((previous) => {
          if (previous.has(current.key)) return previous;
          const next = new Set(previous);
          next.add(current.key);
          start(current.key, current.selection);
          return next;
        });
      }, SELECTION_STILL_MS);
    };
    restart();
    editor.on("selectionUpdate", restart);
    return () => {
      editor.off("selectionUpdate", restart);
      clearTimeout(stillTimerRef.current);
    };
  }, [editor, enabled, currentSelection, start]);

  const open = useCallback(
    (options?: { sheet?: boolean }) => {
      // A click inside the selection bar can blur the editor first; take the
      // selection back before reading it, or it reads as empty.
      const { empty } = editor.state.selection;
      if (empty) editor.chain().focus().run();
      const current = currentSelection();
      if (!current) return;
      setMenu({
        key: current.key,
        selection: current.selection,
        location: describeLocation(current.selection),
        isOpen: true,
        sheet: options?.sheet ?? false,
      });
      if (!enabled) return;
      const cached = cacheRef.current.get(current.key);
      if (cached) setAnswer(cached);
      else start(current.key, current.selection);
    },
    [editor, currentSelection, describeLocation, enabled, start]
  );

  const close = useCallback(() => setMenu((previous) => ({ ...previous, isOpen: false })), []);
  // A request from outside — the right-click menu's one AI row — opens the same dropdown
  // on whatever the editor has selected now.
  const { aiSelectRequests = 0 } = selectionActionHooks ?? {};
  useEffect(() => {
    if (!aiSelectRequests || !enabled) return;
    const { empty } = editor.state.selection;
    if (empty) editor.chain().focus().run();
    open({ sheet: window.matchMedia(PHONE_QUERY).matches });
    // Only a new request opens the menu; the selection itself is read at that moment.
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, [aiSelectRequests, enabled]);

  // Drop in-flight requests when the editor goes away.
  useEffect(
    () => () => {
      inFlightRef.current.forEach((controller) => controller.abort());
      inFlightRef.current.clear();
    },
    []
  );

  // The live state behind the rendered one: a click that lands in the same tick as a close
  // (the bar re-rendering under the pointer) must read the close, not the stale render.
  // The controller lives inside the bar, and the bar is torn down every time a selection
  // scrolls out of view (and rebuilt when it returns). The rebuilt one must not mount with
  // the previous "open": an open commit on mount would land on top of a click's close and
  // swallow it. A mount is not a click — opening is always something a person asks for.
  useEffect(() => {
    setMenu((previous) => (previous.isOpen ? { ...previous, isOpen: false } : previous));
    // Mount only: after that the menu's state is the person's.
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const menuRef = useRef(menu);
  menuRef.current = menu;
  // A block target — a cell, a card, a whole table — gives the bubble menu no text to
  // anchor to, so it never shows. The selection bar's AI button stays reachable anyway:
  // fixed on a phone, and by its shortcut on a desktop.
  const [hasBlockTarget, setHasBlockTarget] = useState(false);
  /** Whether there is a non-empty selection to offer the entry point for. */
  const [hasSelection, setHasSelection] = useState(false);
  useEffect(() => {
    if (!enabled) return;
    const read = () => {
      const { selection } = editor.state;
      const target = selection.$from.parent.type.name;
      // A table cell, a code block or a card is a selection too: the editor's own selection
      // can read as empty in a node view while the browser has text selected. But the
      // document's selection is shared, so a selection another editor holds must not light
      // this one up — count a browser selection only when it is inside this editor.
      const docSelection = editor.view.dom.ownerDocument.getSelection();
      const ours =
        docSelection &&
        docSelection.rangeCount > 0 &&
        editor.view.dom.contains(docSelection.getRangeAt(0).startContainer);
      setHasSelection(!selection.empty || Boolean(ours && docSelection?.toString().trim()));
      setHasBlockTarget(BLOCK_TARGET_NODES.has(target));
    };
    read();
    editor.on("selectionUpdate", read);
    // The editor's events do not fire for every way a selection can appear (a programmatic
    // or assistive selection); the browser's own event covers the rest.
    const doc = editor.view.dom.ownerDocument;
    doc.addEventListener("selectionchange", read);
    return () => {
      editor.off("selectionUpdate", read);
      doc.removeEventListener("selectionchange", read);
    };
  }, [editor, enabled]);

  // The one shortcut, on the editor the person is actually in: Cmd/Ctrl+J opens the
  // dropdown on the current selection (arrows and Esc are the dropdown's own).
  useEffect(() => {
    if (!enabled) return;
    const dom = editor.view.dom;
    const onKeyDown = (event: KeyboardEvent) => {
      if (!(event.metaKey || event.ctrlKey) || event.shiftKey || event.altKey) return;
      if (event.key.toLowerCase() !== SELECTION_AI_SHORTCUT_KEY) return;
      if (!dom.contains(document.activeElement) || !window.getSelection()?.toString().trim()) return;
      event.preventDefault();
      open({ sheet: window.matchMedia(PHONE_QUERY).matches });
    };
    dom.addEventListener("keydown", onKeyDown);
    return () => dom.removeEventListener("keydown", onKeyDown);
  }, [editor, enabled, open]);

  const suggestions = useMemo(() => {
    const current = answer.key === menu.key ? answer : EMPTY;
    const seen = new Set<string>();
    const rows: TSelectionSuggestionRow[] = [];
    for (const suggestion of [...current.instant, ...current.inferred]) {
      const id = suggestionId(suggestion);
      if (seen.has(id)) continue;
      seen.add(id);
      rows.push({ ...suggestion, id });
    }
    // Light learning: the kind this person picked for this selection last time comes first.
    // The app's own ranking (its recorded picks, across documents) wins when it has one.
    const hints =
      selectionAI?.port?.rankHints?.({ textKind: current.textKind, sectionKey: current.sectionKey }) ??
      learnedRef.current[
        selectionInsightKey(
          { selection: menu.selection, title: selectionAI?.documentInfo?.title ?? "", omit: "" },
          current.textKind
        )
      ] ??
      [];
    if (hints.length === 0) return rows;
    // oxlint-disable-next-line no-array-sort -- sorts a copy, never the source.
    return [...rows].sort((left, right) => {
      const leftRank = hints.indexOf(left.kind);
      const rightRank = hints.indexOf(right.kind);
      return (leftRank < 0 ? hints.length : leftRank) - (rightRank < 0 ? hints.length : rightRank);
    });
    // `learned` re-ranks after a pick, `menu.selection` is the selection being ranked.
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, [answer, menu.key, menu.selection, learned, selectionAI]);

  /** Remember a pick here, and tell the app (which stores only the kind and its context). */
  const recordPick = useCallback(
    (suggestion: TSelectionSuggestion) => {
      const textKind = answer.textKind;
      const sectionKey = answer.sectionKey;
      selectionAI?.port?.recordPick?.({ kind: suggestion.kind, textKind, sectionKey });
      const key = selectionInsightKey(
        { selection: menu.selection, title: selectionAI?.documentInfo?.title ?? "", omit: "" },
        textKind
      );
      const kinds = learnedRef.current[key] ?? [];
      learnedRef.current[key] = [suggestion.kind, ...kinds.filter((kind) => kind !== suggestion.kind)].slice(0, 2);
      try {
        window.localStorage.setItem(learnedKey, JSON.stringify(learnedRef.current));
      } catch {
        // Storage full or blocked: the ranking still works for this session.
      }
      setLearned((count) => count + 1);
    },
    [answer.sectionKey, answer.textKind, learnedKey, menu.selection, selectionAI]
  );

  /** Run a suggestion: each kind reaches the app through its own door. */
  const pick = useCallback(
    (suggestion: TSelectionSuggestion) => {
      recordPick(suggestion);
      const text = menu.selection;
      const handlers = selectionAI?.handlers;
      const document = editor.getText();
      switch (suggestion.kind) {
        case "edit":
          if (!onInlineEdit) return;
          void onInlineEdit({
            task: "custom",
            prompt: suggestion.instruction || suggestion.label,
            selection: text,
            document,
            original: text,
            allowBackground: true,
            targetLabel: selectionAI?.documentInfo.surface,
          });
          break;
        case "answer":
          handlers?.onAskCopilot({ text, question: suggestion.instruction || suggestion.label });
          break;
        case "check":
          handlers?.onCheck({ text, question: suggestion.instruction || suggestion.label });
          break;
        case "do":
          handlers?.onPropose({
            text,
            action: suggestion.action ?? "create_work_item",
            instruction: suggestion.instruction || suggestion.label,
          });
          break;
      }
    },
    [editor, menu.selection, onInlineEdit, recordPick, selectionAI]
  );

  /** The free-text box: the person's own instruction, run as an edit of the selection. */
  const ask = useCallback(
    (instruction: string) => {
      if (!onInlineEdit) return;
      void onInlineEdit({
        task: "custom",
        prompt: instruction,
        selection: menu.selection,
        document: editor.getText(),
        original: menu.selection,
        allowBackground: true,
        targetLabel: selectionAI?.documentInfo.surface,
      });
    },
    [editor, menu.selection, onInlineEdit, selectionAI]
  );

  /** One of the old fixed actions, under "More". */
  const legacy = useCallback(
    (action: { key: string; label: string; task: string; extra?: { tone?: string; language?: string } }) => {
      if (!onInlineEdit) return;
      void onInlineEdit({
        task: action.task,
        selection: menu.selection,
        document: editor.getText(),
        original: menu.selection,
        allowBackground: true,
        tone: action.extra?.tone,
        language: action.extra?.language,
        targetLabel: selectionAI?.documentInfo.surface,
      });
    },
    [editor, menu.selection, onInlineEdit, selectionAI]
  );

  return {
    enabled,
    editor,
    /** The dropdown's live state: a close is set in the same commit that renders it. */
    isOpenNow: () => menuRef.current.isOpen,
    hasBlockTarget,
    hasSelection,
    menu,
    suggestions,
    isStreaming: answer.key === menu.key && answer.isStreaming,
    unavailableReason: answer.key === menu.key ? answer.reason : undefined,
    open,
    close,
    pick,
    ask,
    legacy,
  };
}

/**
 * The bubble menu's one AI button. The dropdown it opens is `SelectionAIPopover`, mounted
 * beside the bar so a phone (whose editor draws no bar) and a block target (which the bar
 * cannot anchor to) still reach it. A normal desktop selection opens it from this button.
 */
export function SelectionAIMenu(props: { controller: ReturnType<typeof useSelectionSuggestions> }) {
  const { controller } = props;
  // On a phone the selection bar is not the place for a long menu: the dropdown is a sheet.
  const isPhone = typeof window !== "undefined" && window.matchMedia(PHONE_QUERY).matches;
  if (!controller.enabled) return null;
  return (
    // One group, so the button stays a direct child of the toolbar and a click inside it
    // never dismisses the menu. The dropdown itself is not a child (it is portalled).
    <ToolbarGroup role="group" aria-label="AI actions">
      <ToolbarButton
        type="button"
        size="sm"
        labeled={false}
        aria-label="AI"
        aria-haspopup="dialog"
        aria-expanded={controller.menu.isOpen}
        data-testid="editor-selection-ai"
        data-selection-ai-anchor
        onMouseDown={(event) => event.preventDefault()}
        onClick={(event) => {
          event.stopPropagation();
          // Whether a close is *pending* (not just the rendered state) decides toggle, so a
          // click that lands during the closing commit reopens instead of being swallowed.
          if (controller.isOpenNow()) controller.close();
          else controller.open({ sheet: isPhone });
        }}
      >
        <Icon icon={AiStar1Outline} />
      </ToolbarButton>
    </ToolbarGroup>
  );
}

/**
 * The portalled dropdown itself, always mounted next to (not inside) the selection bar.
 *
 * The bar is `null` while no selection is near the window, and on a phone it never draws a
 * bar at all. If the dropdown lived inside the bar, opening it from those two places would
 * have nothing to render into. Here it is a sibling, portalled to the body and positioned
 * against the selection the same way the bar is. On a phone (or when it was opened from a
 * phone's floating entry) it is a bottom sheet.
 */
export function SelectionAIPopover(props: {
  controller: ReturnType<typeof useSelectionSuggestions>;
  shortcutLabel?: string;
}) {
  const { controller, shortcutLabel } = props;
  if (!controller.enabled) return null;
  const isPhone = typeof window !== "undefined" && window.matchMedia(PHONE_QUERY).matches;
  const { menu } = controller;
  const sheet = menu.sheet || isPhone;
  const reference = useMemo(
    () => (menu.isOpen ? selectionReference(controller.editor) : null),
    [controller, menu.isOpen]
  );
  const { position, setFloating } = useFloatingSurface({
    open: menu.isOpen,
    reference,
    placement: "bottom",
    gap: 6,
  });
  const dropdown = (
    <SelectionAIDropdown
      selection={menu.selection}
      location={menu.location}
      suggestions={controller.suggestions}
      isStreaming={controller.isStreaming}
      unavailableReason={controller.unavailableReason}
      onAsk={controller.ask}
      onPick={controller.pick}
      onLegacyAction={controller.legacy}
      onClose={controller.close}
      sheet={sheet}
      shortcutLabel={shortcutLabel}
    />
  );
  return sheet ? (
    <FloatingSheet open={menu.isOpen} testId="selection-ai-portal">
      {dropdown}
    </FloatingSheet>
  ) : (
    <FloatingSurface
      open={menu.isOpen}
      setFloating={setFloating}
      position={position}
      layer={LAYER.editorPopover}
      testId="selection-ai-portal"
    >
      {dropdown}
    </FloatingSurface>
  );
}

/**
 * A phone's AI entry point. The phone's editor draws no selection bar, so the bar's button
 * is not there to open the dropdown: this button, fixed above the bottom edge, is how a
 * phone reaches the same menu. A desktop has no need of it (the bar is always the entry
 * point there), so it never shows on a desktop.
 */
export function SelectionAIFloatingEntry(props: {
  controller: ReturnType<typeof useSelectionSuggestions>;
  isPhone: boolean;
}) {
  const { controller, isPhone } = props;
  const { hasSelection } = controller;
  if (!controller.enabled || !hasSelection || !isPhone) return null;
  return (
    // Portalled to the body on the bar's own layer: nothing in the document clips it.
    createPortal(
      <div
        className={cn(
          // Clear of the editor's own bottom bar (the sheet is where a comment or a block
          // menu opens), above the safe-area inset.
          "inset-e-3 fixed bottom-[calc(9rem+env(safe-area-inset-bottom))] flex justify-center",
          LAYER.editorFloat
        )}
        data-testid="selection-ai-floating-entry"
      >
        <button
          type="button"
          aria-label="AI"
          aria-haspopup="dialog"
          data-testid="editor-selection-ai-floating"
          data-selection-ai-anchor
          onMouseDown={(event) => event.preventDefault()}
          onClick={() => controller.open({ sheet: isPhone })}
          className={cn(
            "flex items-center gap-1.5 rounded-full border border-subtle bg-surface-1 px-3 py-1.5 text-caption-sm-regular text-secondary shadow-raised-200",
            "hover:bg-layer-1"
          )}
        >
          <span className="size-3.5">
            <Icon icon={AiStar1Outline} />
          </span>
          AI
        </button>
      </div>,
      document.body
    )
  );
}

export { LEGACY_SELECTION_ACTIONS };
