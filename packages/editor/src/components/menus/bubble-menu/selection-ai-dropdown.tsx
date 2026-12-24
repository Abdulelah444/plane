/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

/*
 * The selection dropdown: one AI button, one place to ask.
 *
 * Opens on the selection the moment it is clicked, shows two instant rows
 * chosen by rule (so it is never empty), and fills in the inferred rows as they
 * stream. Opening it is local: the request went out 400 ms after the selection
 * was last still, whether or not anyone opened the dropdown, and a reopen on the
 * same selection and document version reads the cache instead of the network.
 *
 * Keyboard: ↑/↓ move, Enter picks, Esc closes (back out of "More" first).
 * On a phone it is a bottom sheet (the caller decides; see `sheet`).
 */

import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
// plane imports
import { cn } from "@plane/utils";
import { AiStar1Outline, CheckSquareOutline, EditOutline, HelpOutline, PlayOutline } from "@makeplane/propel/icons";
import { Icon } from "@makeplane/propel/components/icon";
import { Collapsible } from "@makeplane/propel/components/collapsible";
// local imports
import type { TSelectionSuggestionRow, TSelectionSuggestionKind } from "@/helpers/selection-suggestions";
import { LEGACY_SELECTION_ACTIONS, selectionSkeletonRows } from "@/helpers/selection-suggestions";

/** The small icon that says what a suggestion does. */
export const SELECTION_SUGGESTION_ICONS: Record<
  TSelectionSuggestionKind,
  React.ComponentType<React.SVGProps<SVGSVGElement>>
> = {
  edit: EditOutline,
  answer: HelpOutline,
  check: CheckSquareOutline,
  do: PlayOutline,
};

/** What each kind means, in one word, for the icon's accessible label. */
export const SELECTION_SUGGESTION_KIND_LABELS: Record<TSelectionSuggestionKind, string> = {
  edit: "Edit",
  answer: "Answer",
  check: "Check",
  do: "Do",
};

export type TSelectionAIDropdownProps = {
  /** The selected text, shown as a short quotation above the rows. */
  selection: string;
  /** Where the selection sits, in words ("Requests · table row R3"). */
  location?: string;
  /** The rows to show: instant first, inferred as they arrive. */
  suggestions: TSelectionSuggestionRow[];
  /** True while the inferred rows are still coming. */
  isStreaming?: boolean;
  /** The inferred list could not be produced (no provider, switched off). */
  unavailableReason?: string;
  /** Run the free-text box as an edit of the selection. */
  onAsk: (instruction: string) => void;
  /** Pick a suggestion. */
  onPick: (suggestion: TSelectionSuggestionRow) => void;
  /** One of the old fixed actions, under "More". */
  onLegacyAction: (action: {
    key: string;
    label: string;
    task: string;
    extra?: { tone?: string; language?: string };
  }) => void;
  /** Close: Esc, a click outside, or the phone sheet's grabber. */
  onClose: () => void;
  /** A phone: the dropdown is a bottom sheet. */
  sheet?: boolean;
  /** The shortcut that opens this, shown as a hint. */
  shortcutLabel?: string;
};

const KIND_ORDER: Record<TSelectionSuggestionKind, number> = { edit: 0, answer: 1, check: 2, do: 3 };

/** The rows, in the order the dropdown lists them: by kind, instant and inferred interleaved. */
export const orderSelectionSuggestions = (suggestions: TSelectionSuggestionRow[]): TSelectionSuggestionRow[] =>
  // oxlint-disable-next-line no-array-sort -- sorts a copy, never the source.
  [...suggestions].sort((left, right) => {
    if (left.instant !== right.instant) return left.instant ? -1 : 1;
    return KIND_ORDER[left.kind] - KIND_ORDER[right.kind];
  });

export function SelectionAIDropdown(props: TSelectionAIDropdownProps) {
  const {
    selection,
    location,
    suggestions,
    isStreaming = false,
    unavailableReason,
    onAsk,
    onPick,
    onLegacyAction,
    onClose,
    sheet = false,
    shortcutLabel,
  } = props;
  // states
  const [instruction, setInstruction] = useState("");
  const [activeIndex, setActiveIndex] = useState(-1);
  // refs
  const rootRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const listId = useId();

  const rows = useMemo(() => orderSelectionSuggestions(suggestions), [suggestions]);
  const skeletons = selectionSkeletonRows(rows.length, isStreaming ? 3 : 0);

  // Focus the text box on open so typing just works; keep the page from scrolling.
  useLayoutEffect(() => {
    inputRef.current?.focus({ preventScroll: true });
  }, []);

  // Esc anywhere closes it, whichever element holds focus.
  useEffect(() => {
    const onEscape = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      event.stopPropagation();
      onClose();
    };
    document.addEventListener("keydown", onEscape, true);
    return () => document.removeEventListener("keydown", onEscape, true);
  }, [onClose]);

  // A click outside closes the menu; a click on the AI button (which toggles it)
  // and the editor's own selection (which moves the menu) do not.
  useEffect(() => {
    const handlePointer = (event: MouseEvent) => {
      const target = event.target as HTMLElement | null;
      if (!target) return;
      if (rootRef.current?.contains(target)) return;
      if (target.closest("[data-selection-ai-anchor]")) return;
      if (target.closest(".ProseMirror")) {
        // Re-anchor to the new selection instead of closing abruptly.
        if (window.getSelection()?.toString().trim()) return;
      }
      onClose();
    };
    document.addEventListener("mousedown", handlePointer, true);
    return () => document.removeEventListener("mousedown", handlePointer, true);
  }, [onClose]);

  const pick = useCallback(
    (suggestion: TSelectionSuggestionRow) => {
      onPick(suggestion);
      onClose();
    },
    [onPick, onClose]
  );

  const submitInstruction = useCallback(() => {
    const text = instruction.trim();
    if (!text) return;
    onAsk(text);
    onClose();
  }, [instruction, onAsk, onClose]);

  const handleKeyDown = useCallback(
    (event: React.KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        onClose();
        return;
      }
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        if (rows.length === 0) return;
        event.preventDefault();
        setActiveIndex((current) => {
          const next = event.key === "ArrowDown" ? current + 1 : current - 1;
          if (next < 0) return rows.length - 1;
          if (next >= rows.length) return 0;
          return next;
        });
        return;
      }
      if (event.key === "Enter" && !event.shiftKey && activeIndex >= 0 && rows[activeIndex]) {
        event.preventDefault();
        pick(rows[activeIndex]);
      }
    },
    [rows, activeIndex, pick, onClose]
  );

  const quoted = selection.replace(/\s+/g, " ").trim();
  const illustration = quoted.length > 90 ? `${quoted.slice(0, 89).trimEnd()}…` : quoted;

  return (
    // Solid and bordered: whatever text sits behind it never shows through. The frame is
    // the scrolling box; the portal around it (see FloatingSurface) does the positioning.
    <div
      ref={rootRef}
      className={cn(
        "flex flex-col overflow-hidden border border-subtle bg-surface-1 text-left shadow-raised-200",
        sheet ? "max-h-[80vh] w-full rounded-t-xl" : "max-h-[70vh] w-[24rem] rounded-md"
      )}
      // A dialog that can hold focus: Esc is handled by the root's keydown, and a global
      // listener is the backstop for when focus has drifted outside it (a re-render, a
      // click in the editor behind).
      role="dialog"
      tabIndex={-1}
      aria-label="AI actions for the selection"
      data-testid="selection-ai-dropdown"
      data-sheet={sheet ? "true" : "false"}
      onKeyDown={handleKeyDown}
    >
      <div className="flex min-h-0 flex-col overflow-y-auto">
        {sheet && <div className="mx-auto mt-2 h-1 w-10 rounded-full bg-layer-3" aria-hidden="true" />}

        <div className="flex flex-col gap-2 p-2">
          {quoted && (
            <div
              className="flex items-start gap-1.5 text-caption-sm-regular text-tertiary"
              data-testid="selection-ai-quote"
            >
              <span className="mt-0.5 size-3.5">
                <Icon icon={AiStar1Outline} />
              </span>
              <span className="min-w-0">
                <span className="text-secondary">“{illustration}”</span>
                {location && <span className="text-tertiary"> · {location}</span>}
              </span>
            </div>
          )}
          <textarea
            ref={inputRef}
            rows={2}
            value={instruction}
            onChange={(event) => setInstruction(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.shiftKey) {
                event.preventDefault();
                submitInstruction();
              }
            }}
            placeholder="Ask or tell the AI what to do with this..."
            aria-label="Ask or tell the AI what to do with this"
            data-testid="selection-ai-input"
            className="w-full resize-none rounded-sm border border-subtle bg-layer-1 px-2 py-1.5 text-body-sm-regular text-primary outline-none placeholder:text-tertiary focus:border-accent-strong"
          />
        </div>

        <div className="border-t border-subtle px-1 pb-1" role="listbox" id={listId} aria-label="Suggested actions">
          {rows.map((suggestion, index) => {
            const KindIcon = SELECTION_SUGGESTION_ICONS[suggestion.kind];
            return (
              <button
                key={suggestion.id}
                type="button"
                role="option"
                aria-selected={activeIndex === index}
                data-testid="selection-ai-suggestion"
                data-kind={suggestion.kind}
                data-instant={suggestion.instant ? "true" : "false"}
                onMouseDown={(event) => event.preventDefault()}
                onClick={() => pick(suggestion)}
                className={cn(
                  "flex w-full items-center gap-2 rounded-sm px-2 py-1.5 text-left text-body-sm-regular text-primary",
                  activeIndex === index ? "bg-layer-2" : "hover:bg-layer-1"
                )}
              >
                <span
                  className="size-3.5 shrink-0 text-tertiary"
                  title={SELECTION_SUGGESTION_KIND_LABELS[suggestion.kind]}
                  aria-label={SELECTION_SUGGESTION_KIND_LABELS[suggestion.kind]}
                  data-testid="selection-ai-kind"
                >
                  <Icon icon={KindIcon} />
                </span>
                <span className="min-w-0 flex-1 truncate">{suggestion.label}</span>
              </button>
            );
          })}

          {skeletons.map((index) => (
            <div
              key={`skeleton-${index}`}
              className="flex items-center gap-2 px-2 py-2"
              aria-hidden="true"
              data-testid="selection-ai-skeleton"
            >
              <span className="size-3.5 shrink-0 animate-pulse rounded-sm bg-layer-2" />
              <span
                className="h-3 animate-pulse rounded-sm bg-layer-2"
                style={{ width: `${55 + ((index * 17) % 30)}%` }}
              />
            </div>
          ))}

          {rows.length === 0 && skeletons.length === 0 && (
            <p className="px-2 py-2 text-caption-sm-regular text-tertiary" data-testid="selection-ai-empty">
              {unavailableReason ?? "Type what you want, or open More for the usual actions."}
            </p>
          )}
        </div>

        <div className="border-t border-subtle px-1 pb-1">
          <Collapsible
            trigger={
              <span className="px-2 text-caption-sm-regular text-tertiary" data-testid="selection-ai-more">
                More
              </span>
            }
            hug
          >
            <div className="flex flex-wrap gap-1 px-2 pb-1.5">
              {LEGACY_SELECTION_ACTIONS.map((action) => (
                <button
                  key={action.key}
                  type="button"
                  data-testid={`selection-ai-legacy-${action.key}`}
                  onMouseDown={(event) => event.preventDefault()}
                  onClick={() => {
                    onLegacyAction(action);
                    onClose();
                  }}
                  className="rounded-full border border-subtle px-2 py-0.5 text-caption-sm-regular text-secondary hover:bg-layer-1"
                >
                  {action.label}
                </button>
              ))}
            </div>
          </Collapsible>
        </div>

        <div className="flex items-center justify-between gap-2 border-t border-subtle px-2 py-1 text-caption-xs-regular text-tertiary">
          <span>↑↓ to pick · Enter · Esc to close</span>
          {shortcutLabel && <span data-testid="selection-ai-shortcut">{shortcutLabel}</span>}
        </div>
      </div>
    </div>
  );
}
