/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useMemo, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
// plane imports
import { AiStar1Outline, ArrowExpandOutline, RefreshOutline } from "@makeplane/propel/icons";
import { Button } from "@makeplane/propel/components/button";
import { useTranslation } from "@plane/i18n";
import { cn } from "@plane/utils";

export type InlineEditDialogProps = {
  isOpen: boolean;
  draft: string | null;
  isStreaming: boolean;
  error: string | null;
  /** True while the ``/ai`` free-form task is waiting on the user's prompt. */
  needsPrompt: boolean;
  /** The task the draft is for (``improve``, ``shorten``, ``custom``…): names the dialog. */
  task?: string;
  /** Where the draft goes when accepted, e.g. "work item description" — said in the header. */
  targetLabel?: string;
  /** The text the draft would replace; when present the dialog reviews as a diff. */
  original?: string;
  /** True when accepting appends instead of replacing (the ``continue`` task). */
  isAppend?: boolean;
  /** Whether "Run in background" is offered: the host has a Copilot panel to hand it to. */
  canRunInBackground?: boolean;
  onAccept: () => void;
  onDiscard: () => void;
  /** Re-run the last request; a rewritten instruction becomes the new request. */
  onTryAgain: (instruction?: string) => void;
  onPromptSubmit: (prompt: string) => void;
  /** Send the request to the Copilot panel and keep writing here. */
  onRunInBackground?: () => void;
};

/** The title per task, so the dialog says what it is doing rather than "AI draft". */
const TITLE_KEY: Record<string, string> = {
  improve: "copilot.inline_dialog.title_improve",
  shorten: "copilot.inline_dialog.title_shorten",
  lengthen: "copilot.inline_dialog.title_lengthen",
  fix: "copilot.inline_dialog.title_fix",
  tone: "copilot.inline_dialog.title_tone",
  translate: "copilot.inline_dialog.title_translate",
  summarise: "copilot.inline_dialog.title_summarise",
  continue: "copilot.inline_dialog.title_continue",
  custom: "copilot.inline_dialog.title_custom",
};

/** Words and the whitespace between them, so a diff can be drawn by joining the parts back. */
function splitWords(value: string): string[] {
  return value.split(/(\s+)/).filter((token) => token.length > 0);
}

/**
 * One word-level diff between the original text and the draft. A tiny LCS over
 * words keeps the review honest — what changed is visible at a glance — without
 * pulling a diff dependency into the editor bundle.
 *
 * Returns the draft's words, each marked kept or changed, with runs of the same
 * state merged. Changed words carry their own index so a caller can key them.
 */
export function diffWords(before: string, after: string): { key: string; text: string; changed: boolean }[] {
  const a = splitWords(before);
  const b = splitWords(after);
  // Beyond this the table would cost more than the review is worth: show the
  // draft whole rather than a page of noise.
  if (a.length * b.length > 250_000) return [{ key: "0", text: after, changed: true }];

  const lengths: number[][] = Array.from({ length: a.length + 1 }, () => Array<number>(b.length + 1).fill(0));
  for (let i = a.length - 1; i >= 0; i--) {
    for (let j = b.length - 1; j >= 0; j--) {
      lengths[i][j] = a[i] === b[j] ? lengths[i + 1][j + 1] + 1 : Math.max(lengths[i + 1][j], lengths[i][j + 1]);
    }
  }

  const parts: { key: string; text: string; changed: boolean }[] = [];
  const push = (text: string, changed: boolean) => {
    const last = parts[parts.length - 1];
    // Keep the first key of a run: `${mode}-${index it started at}` is unique
    // across the whole diff because runs never overlap.
    if (last && last.changed === changed) last.text += text;
    else parts.push({ key: `${changed ? "add" : "keep"}-${parts.length}`, text, changed });
  };
  let i = 0;
  let j = 0;
  while (i < a.length && j < b.length) {
    if (a[i] === b[j]) {
      push(b[j], false);
      i++;
      j++;
    } else if (lengths[i + 1][j] >= lengths[i][j + 1]) {
      i++;
    } else {
      push(b[j], true);
      j++;
    }
  }
  while (j < b.length) {
    push(b[j], true);
    j++;
  }
  return parts;
}

/**
 * The inline-edit draft dialog — the one review surface every writing surface
 * shares. For the ``/ai`` free-form task it first shows a prompt box; for the
 * fixed selection actions it streams straight away.
 *
 * Review is a before/after: the text the draft would replace, then the draft
 * with what changed marked, so Accept is a real decision and not a leap of
 * faith. Try again re-runs the same request as it is, and an optional
 * instruction ("shorter, keep the numbers") turns it into a better one.
 *
 * "Run in background" hands the request to the Copilot panel, which keeps it
 * (and the text it is about) as context and takes the person's next message —
 * so a long ask never holds the editor hostage.
 */
export function InlineEditDialog(props: InlineEditDialogProps) {
  const {
    isOpen,
    draft,
    isStreaming,
    error,
    needsPrompt,
    task = "custom",
    targetLabel,
    original,
    isAppend = false,
    canRunInBackground = false,
    onAccept,
    onDiscard,
    onTryAgain,
    onPromptSubmit,
    onRunInBackground,
  } = props;
  const { t } = useTranslation();
  const [prompt, setPrompt] = useState("");
  const [instruction, setInstruction] = useState("");
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const dialogRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (isOpen) {
      setPrompt("");
      setInstruction("");
      inputRef.current?.focus();
    }
  }, [isOpen, needsPrompt]);

  // Escape cancels the draft (a modal the person can always leave without writing).
  useEffect(() => {
    if (!isOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.stopPropagation();
        onDiscard();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [isOpen, onDiscard]);

  const title = t(TITLE_KEY[task] ?? "copilot.inline_dialog.dialog_label");
  const placedIn = targetLabel
    ? t(isAppend ? "copilot.inline_dialog.target_appends" : "copilot.inline_dialog.target_replaces", {
        target: targetLabel,
      })
    : null;

  const diff = useMemo(
    () => (original && original.trim() && draft ? diffWords(original, draft) : null),
    [original, draft]
  );

  if (!isOpen) return null;

  const canSendToBackground = canRunInBackground && Boolean(onRunInBackground) && !isStreaming;
  const handleInstructionRetry = () => {
    onTryAgain(instruction.trim() || undefined);
    setInstruction("");
  };

  return (
    // A modal draft: Escape and Discard are the ways out, so a stray click on the
    // backdrop never throws away a streamed draft.
    <div className="fixed inset-0 z-[200] flex items-center justify-center bg-black/20 p-4">
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className="flex max-h-[80vh] w-full max-w-2xl flex-col overflow-hidden rounded-lg border border-subtle bg-surface-1 shadow-raised-200"
      >
        <div className="flex items-center gap-2 border-b border-subtle px-4 py-3">
          <AiStar1Outline className="size-4 shrink-0 text-secondary" />
          <div className="flex min-w-0 flex-col">
            <span className="truncate text-body-sm-medium">{title}</span>
            {placedIn && !needsPrompt && (
              <span className="truncate text-caption-sm-regular text-tertiary">{placedIn}</span>
            )}
          </div>
          {isStreaming && (
            <span className="ml-auto flex shrink-0 items-center gap-1.5 text-caption-sm-regular text-tertiary">
              <span aria-hidden className="inline-block size-1.5 animate-pulse rounded-full bg-accent-primary" />
              {t("copilot.inline_dialog.running")}
            </span>
          )}
        </div>

        {needsPrompt && (
          <div className="p-4">
            <label htmlFor="inline-edit-prompt" className="mb-1.5 block text-caption-sm-regular text-secondary">
              {t("copilot.inline_dialog.prompt_label")}
            </label>
            <textarea
              id="inline-edit-prompt"
              ref={inputRef}
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              placeholder={t("copilot.inline_dialog.prompt_placeholder")}
              className="min-h-24 w-full resize-none rounded-md border border-subtle bg-surface-2 p-3 text-body-sm-regular outline-none placeholder:text-placeholder"
            />
            <div className="mt-3 flex items-center justify-between gap-2">
              {canSendToBackground ? (
                <button
                  type="button"
                  className="flex items-center gap-1 rounded-sm p-1 text-body-xs-medium text-tertiary outline-none hover:bg-layer-1"
                  title={t("copilot.inline_dialog.run_in_background_title")}
                  onClick={onRunInBackground}
                >
                  <ArrowExpandOutline className="size-3.5" />
                  {t("copilot.inline_dialog.run_in_background")}
                </button>
              ) : (
                <span />
              )}
              <div className="flex items-center gap-2">
                <Button
                  variant="secondary"
                  size="sm"
                  stretch="auto"
                  label={t("copilot.inline_dialog.cancel")}
                  onClick={onDiscard}
                />
                <Button
                  variant="primary"
                  size="sm"
                  stretch="auto"
                  label={t("copilot.inline_dialog.generate")}
                  disabled={!prompt.trim()}
                  onClick={() => onPromptSubmit(prompt.trim())}
                />
              </div>
            </div>
          </div>
        )}

        {(draft || isStreaming || error) && !needsPrompt && (
          <div className="vertical-scrollbar scrollbar-sm min-h-40 flex-1 overflow-y-auto p-4">
            {error ? (
              <p className="text-body-sm-regular text-danger-primary">{error}</p>
            ) : (
              <div className="flex flex-col gap-4">
                {original?.trim() && (
                  <section aria-label={t("copilot.inline_dialog.before")}>
                    <h3 className="mb-1 text-caption-sm-medium text-tertiary uppercase">
                      {t("copilot.inline_dialog.before")}
                    </h3>
                    <p className="decoration-danger-primary/40 max-h-32 overflow-y-auto rounded-md bg-surface-2 p-2 text-body-sm-regular whitespace-pre-wrap text-secondary line-through">
                      {original}
                    </p>
                  </section>
                )}
                <section aria-label={isAppend ? undefined : t("copilot.inline_dialog.after")}>
                  {!original?.trim() && !isAppend && (
                    <p className="mb-1 text-caption-sm-regular text-tertiary">
                      {t("copilot.inline_dialog.empty_original")}
                    </p>
                  )}
                  {diff && !isStreaming ? (
                    <p className="text-body-sm-regular whitespace-pre-wrap" data-testid="inline-edit-diff">
                      {diff.map((part) =>
                        part.changed ? (
                          <mark key={part.key} className="rounded-sm bg-accent-primary/20 text-primary">
                            {part.text}
                          </mark>
                        ) : (
                          <span key={part.key}>{part.text}</span>
                        )
                      )}
                    </p>
                  ) : (
                    <div className="prose-sm max-w-none prose">
                      <ReactMarkdown remarkPlugins={[remarkGfm]}>{draft ?? ""}</ReactMarkdown>
                    </div>
                  )}
                </section>
              </div>
            )}
          </div>
        )}

        {(draft || error) && !needsPrompt && (
          <div className="flex flex-col gap-2 border-t border-subtle px-4 py-3">
            <div className="flex items-center gap-2">
              <input
                type="text"
                value={instruction}
                onChange={(event) => setInstruction(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && !event.shiftKey) {
                    event.preventDefault();
                    handleInstructionRetry();
                  }
                }}
                placeholder={t("copilot.inline_dialog.improve_placeholder")}
                aria-label={t("copilot.inline_dialog.improve_placeholder")}
                className="min-w-0 flex-1 rounded-sm border border-subtle bg-surface-2 px-2 py-1 text-body-xs-regular outline-none placeholder:text-placeholder"
              />
              <button
                type="button"
                className="flex shrink-0 items-center gap-1 rounded-sm p-1 text-body-xs-medium text-tertiary outline-none hover:bg-layer-1 disabled:opacity-50"
                onClick={handleInstructionRetry}
                title={t("copilot.inline_dialog.try_again_hint")}
                disabled={isStreaming}
              >
                <RefreshOutline className={cn("size-3.5", { "animate-spin": isStreaming })} />
                {t("copilot.inline_dialog.try_again")}
              </button>
            </div>
            <div className="flex items-center justify-between gap-2">
              {canSendToBackground ? (
                <button
                  type="button"
                  className="flex items-center gap-1 rounded-sm p-1 text-body-xs-medium text-tertiary outline-none hover:bg-layer-1"
                  title={t("copilot.inline_dialog.run_in_background_title")}
                  onClick={onRunInBackground}
                >
                  <ArrowExpandOutline className="size-3.5" />
                  {t("copilot.inline_dialog.run_in_background")}
                </button>
              ) : (
                <span />
              )}
              <div className="flex items-center gap-2">
                <Button
                  variant="secondary"
                  size="sm"
                  stretch="auto"
                  label={t("copilot.inline_dialog.discard")}
                  onClick={onDiscard}
                />
                <Button
                  variant="primary"
                  size="sm"
                  stretch="auto"
                  label={t("copilot.inline_dialog.accept")}
                  onClick={onAccept}
                  disabled={!draft || isStreaming}
                />
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
