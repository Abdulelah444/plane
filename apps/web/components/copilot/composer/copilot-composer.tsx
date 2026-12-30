/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useCallback, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "@plane/i18n";
import { CloseOutline, AtOutline } from "@makeplane/propel/icons";

import { CommandPicker } from "./command-picker";
import { COPILOT_COMMANDS, expandCommand } from "./commands";
import { MentionPicker } from "./mention-picker";
import { COPILOT_MENTION_KIND_ORDER, mentionKey, type TCopilotMention } from "./mentions";
import { matchTrigger, mentionToken, replaceTrigger, type TComposerTrigger } from "./trigger";
import { useCopilotMentions } from "./use-copilot-mentions";

type Props = {
  workspaceSlug: string;
  /** The controlled input text (owned by the panel). */
  value: string;
  onChange: (value: string) => void;
  /** Ref to the underlying textarea, used for focus and caret placement. */
  inputRef: React.RefObject<HTMLTextAreaElement | null>;
  /** The mentions currently attached to the message (as context chips). */
  mentions: TCopilotMention[];
  onAddMention: (mention: TCopilotMention) => void;
  onRemoveMention: (key: string) => void;
  /** Whether @-mentions and /-commands are enabled for this user. */
  enabled: boolean;
  /** Called for Enter-to-send (no picker open) and never while a picker is open. */
  onSubmit: () => void;
  /** Called with files dropped onto the input. */
  onDropFiles?: (files: File[]) => void;
  /** Called with files pasted into the input (images, documents, …). */
  onPasteFiles?: (files: File[]) => void;
  /** The active provider's context window in tokens, for the budget readout. */
  contextWindow?: number | null;
};

/**
 * The Copilot's chat input. Replaces the bare textarea with a light rich input:
 * typing ``@`` opens a mention picker (work items, pages, modules, cycles,
 * views, projects, people, vault files) and typing ``/`` opens the slash-command
 * picker; both are keyboard-navigable and insert a token / an expanded prompt
 * back into the message. Mentions become context chips sent with the message.
 */
export function CopilotComposer(props: Props) {
  const { workspaceSlug, value, onChange, inputRef, mentions, onAddMention, onRemoveMention, enabled, onSubmit } =
    props;
  const { onDropFiles, onPasteFiles, contextWindow } = props;
  const { t } = useTranslation();

  // The active @// trigger at the caret (null when none is being composed).
  const [trigger, setTrigger] = useState<TComposerTrigger | null>(null);
  // The highlighted index within the active picker's list.
  const [active, setActive] = useState(0);

  // Mention candidates from the backend, scoped to the active mention query.
  const loadedMentions = useCopilotMentions(
    enabled && trigger?.sigil === "@" ? workspaceSlug : "",
    trigger?.sigil === "@" ? trigger.query : ""
  );

  // The mention list to show: backend results filtered to the current query so
  // typing narrows instantly, then ordered by kind so the picker's grouping and
  // the keyboard highlight stay in lockstep.
  const mentionItems = useMemo(() => {
    const q = (trigger?.query ?? "").trim().toLowerCase();
    const filtered = q
      ? loadedMentions.filter(
          (mention) => mention.title.toLowerCase().includes(q) || (mention.label ?? "").toLowerCase().includes(q)
        )
      : loadedMentions;
    const rank = (kind: TCopilotMention["kind"]) => {
      const index = COPILOT_MENTION_KIND_ORDER.indexOf(kind);
      return index === -1 ? COPILOT_MENTION_KIND_ORDER.length : index;
    };
    // oxlint-disable-next-line no-array-sort -- sorts a copy, never the hook's array.
    return [...filtered].sort((a, b) => rank(a.kind) - rank(b.kind));
  }, [loadedMentions, trigger?.query]);

  // The command list to show for the active / query.
  const commandItems = useMemo(() => {
    const q = (trigger?.query ?? "").trim().toLowerCase();
    return q ? COPILOT_COMMANDS.filter((command) => command.trigger.startsWith(q)) : [...COPILOT_COMMANDS];
  }, [trigger?.query]);

  /** Re-derive the trigger from the current text and caret. */
  const syncTrigger = useCallback((text: string, caret: number) => {
    setTrigger(matchTrigger(text, caret));
    setActive(0);
  }, []);

  /** Defer caret placement until the controlled value has re-rendered. */
  const pendingCaret = useRef<number | null>(null);
  useLayoutEffect(() => {
    const position = pendingCaret.current;
    pendingCaret.current = null;
    if (position === null) return;
    const element = inputRef.current;
    if (!element) return;
    element.focus();
    element.setSelectionRange(position, position);
  });

  /** Request a caret position for after the next render. */
  const placeCaret = useCallback((position: number) => {
    pendingCaret.current = position;
  }, []);

  const handleChange = useCallback(
    (event: React.ChangeEvent<HTMLTextAreaElement>) => {
      const next = event.target.value;
      onChange(next);
      if (enabled) syncTrigger(next, event.target.selectionStart ?? next.length);
      else setTrigger(null);
    },
    [onChange, enabled, syncTrigger]
  );

  const handleKeyUp = useCallback(() => {
    if (!enabled) return;
    const element = inputRef.current;
    if (element) syncTrigger(value, element.selectionStart ?? value.length);
  }, [enabled, inputRef, value, syncTrigger]);

  const handleSelect = useCallback(() => {
    if (!enabled || !trigger) return;
    const element = inputRef.current;
    if (element) syncTrigger(value, element.selectionEnd ?? value.length);
  }, [enabled, trigger, inputRef, value, syncTrigger]);

  /** Insert a mention token and attach the mention to the message context. */
  const chooseMention = useCallback(
    (mention: TCopilotMention) => {
      if (!trigger) return;
      const token = mentionToken(mention);
      const next = replaceTrigger(value, trigger, token);
      onChange(next);
      onAddMention(mention);
      setTrigger(null);
      setActive(0);
      placeCaret(trigger.start + token.length);
    },
    [trigger, value, onChange, onAddMention, placeCaret]
  );

  /** Expand a chosen command into its prompt template. */
  const chooseCommand = useCallback(
    (command: (typeof COPILOT_COMMANDS)[number]) => {
      if (!trigger) return;
      const expanded = expandCommand(t, command);
      const next = replaceTrigger(value, trigger, expanded);
      onChange(next);
      setTrigger(null);
      setActive(0);
      placeCaret(trigger.start + expanded.length);
    },
    [trigger, value, onChange, t, placeCaret]
  );

  const itemCount = trigger?.sigil === "@" ? mentionItems.length : commandItems.length;

  // The character count appears once the message is long, and — when the
  // provider's context window is known — how much of the model's budget the
  // message alone would use (a rough 4 chars/token estimate, matching the
  // server's token estimate).
  const charCount = value.length;
  const showCount = charCount >= 2000;
  const budgetPercent =
    contextWindow && contextWindow > 0 ? Math.min(100, Math.round((charCount / 4 / contextWindow) * 100)) : null;

  const handleKeyDown = useCallback(
    (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
      // An open picker owns arrow/Enter/Escape before any send logic.
      if (trigger && enabled) {
        if (event.key === "ArrowDown") {
          event.preventDefault();
          setActive((index) => Math.min(index + 1, itemCount - 1));
          return;
        }
        if (event.key === "ArrowUp") {
          event.preventDefault();
          setActive((index) => Math.max(index - 1, 0));
          return;
        }
        if (event.key === "Enter" || event.key === "Tab") {
          event.preventDefault();
          if (trigger.sigil === "@") {
            const mention = mentionItems[active];
            if (mention) chooseMention(mention);
          } else {
            const command = commandItems[active];
            if (command) chooseCommand(command);
          }
          return;
        }
        if (event.key === "Escape") {
          event.preventDefault();
          setTrigger(null);
          setActive(0);
          return;
        }
      }

      if (event.key === "Escape") {
        // Esc clears a typed draft first, then blurs; it never closes the panel.
        event.stopPropagation();
        if (value) onChange("");
        else event.currentTarget.blur();
      } else if (event.key === "Enter" && !event.shiftKey) {
        event.preventDefault();
        onSubmit();
      }
    },
    [
      trigger,
      enabled,
      itemCount,
      active,
      mentionItems,
      commandItems,
      chooseMention,
      chooseCommand,
      value,
      onChange,
      onSubmit,
    ]
  );

  return (
    <div className="relative">
      {mentions.length > 0 && (
        <div className="mb-1.5 flex flex-wrap items-center gap-1.5" data-testid="copilot-mention-chips">
          {mentions.map((mention) => (
            <span
              key={mentionKey(mention)}
              className="flex items-center gap-1 rounded-full border border-subtle bg-layer-2 py-0.5 pr-1 pl-2 text-caption-sm-regular text-secondary"
            >
              <AtOutline className="size-3 shrink-0 text-tertiary" />
              <span className="max-w-44 truncate">{mentionToken(mention)}</span>
              <button
                type="button"
                onClick={() => onRemoveMention(mentionKey(mention))}
                aria-label={t("copilot.panel.remove_from_context", { name: mention.title })}
                className="grid size-5 place-items-center rounded-full text-tertiary hover:text-danger-primary"
              >
                <CloseOutline className="size-3" />
              </button>
            </span>
          ))}
        </div>
      )}

      <textarea
        ref={inputRef}
        className="min-h-16 w-full resize-none rounded-sm border border-subtle bg-layer-2 p-2 text-body-sm-regular text-primary outline-none focus:border-accent-strong"
        placeholder={t("copilot.panel.input_placeholder")}
        value={value}
        onChange={handleChange}
        onKeyUp={handleKeyUp}
        onSelect={handleSelect}
        onKeyDown={handleKeyDown}
        onDragOver={(event) => event.preventDefault()}
        onDrop={(event) => {
          event.preventDefault();
          const files = event.dataTransfer?.files ? Array.from(event.dataTransfer.files) : [];
          if (files.length) onDropFiles?.(files);
        }}
        onPaste={(event) => {
          const files = event.clipboardData?.files ? Array.from(event.clipboardData.files) : [];
          if (files.length) {
            onPasteFiles?.(files);
            // Do not let an image paste also drop its (often empty/URL) text.
            if (!event.clipboardData.getData("text")) event.preventDefault();
          }
        }}
      />

      {showCount && (
        <div className="mt-1 text-right text-caption-xs-regular text-tertiary" data-testid="copilot-char-count">
          {t("copilot.panel.char_count", { count: charCount.toLocaleString() })}
          {budgetPercent !== null && ` · ${budgetPercent}% ${t("copilot.panel.of_model_budget")}`}
        </div>
      )}

      {enabled && trigger?.sigil === "@" && (
        <div className="absolute right-0 bottom-full left-0 mb-1">
          <MentionPicker
            items={mentionItems}
            active={active}
            onSelect={chooseMention}
            onHover={(index) => setActive(index)}
          />
        </div>
      )}

      {enabled && trigger?.sigil === "/" && (
        <div className="absolute right-0 bottom-full left-0 mb-1">
          <CommandPicker
            commands={commandItems}
            active={active}
            onSelect={chooseCommand}
            onHover={(index) => setActive(index)}
          />
        </div>
      )}
    </div>
  );
}
