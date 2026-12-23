/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useCallback, useMemo, useRef, useState } from "react";
// plane imports
import { type TInlineEditParams } from "@plane/editor";
import { useTranslation } from "@plane/i18n";
import { AICopilotService } from "@plane/services";
// hooks
import { useCopilot } from "@/hooks/store/use-copilot";
import { useCopilotContextStore } from "@/hooks/store/use-copilot-context";
// local imports
import { copilotAskPrompt } from "@/components/copilot/copilot-ask-prompts";
import { copilotTargetFrom } from "@/components/copilot/use-copilot-inline";

const copilotService = new AICopilotService();

/**
 * The fallback label for a surface that did not name itself. Every host passes
 * its own ("work item description", "page body", "a comment") in `targetLabel`;
 * this one only shows up for a caller nobody thought of yet.
 */
const DEFAULT_TARGET_LABEL = "the document";

const escapeHtml = (text: string) => text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

/** The inline-edit tasks that append to the document instead of replacing text. */
const APPEND_TASKS = new Set(["continue"]);

/** Whether an accepted draft of ``task`` appends rather than replaces. */
const appendsToDocument = (task: string) => APPEND_TASKS.has(task);

/**
 * A minimal Markdown → HTML conversion for inline-edit drafts. The editor's
 * ``insertContent`` accepts HTML, so the streamed Markdown draft is turned into
 * paragraphs, headings, bullets and task lists before it is inserted. Deliberately
 * small: the draft is prose, not a full document.
 */
export function inlineEditMarkdownToHtml(markdown: string): string {
  const lines = markdown.replace(/\r\n/g, "\n").split("\n");
  const out: string[] = [];
  let paragraph: string[] = [];
  let list: string[] = [];
  let listOrdered = false;

  const flushParagraph = () => {
    if (paragraph.length) {
      out.push(`<p>${paragraph.map(escapeHtml).join(" ").trim()}</p>`);
      paragraph = [];
    }
  };
  const flushList = () => {
    if (list.length) {
      const tag = listOrdered ? "ol" : "ul";
      out.push(`<${tag}>${list.map((item) => `<li><p>${escapeHtml(item)}</p></li>`).join("")}</${tag}>`);
      list = [];
    }
  };

  for (const raw of lines) {
    const line = raw.trimEnd();
    const heading = line.match(/^(#{1,6})\s+(.*)$/);
    if (heading) {
      flushParagraph();
      flushList();
      const level = heading[1].length;
      out.push(`<h${level}>${escapeHtml(heading[2].trim())}</h${level}>`);
      continue;
    }
    const bullet = line.match(/^\s*[-*+]\s+(.*)$/);
    const ordered = line.match(/^\s*\d+[.)]\s+(.*)$/);
    if (bullet || ordered) {
      flushParagraph();
      const isOrdered = ordered !== null;
      if (list.length && isOrdered !== listOrdered) flushList();
      listOrdered = isOrdered;
      list.push((ordered || bullet)![1].trim());
      continue;
    }
    if (!line.trim()) {
      flushParagraph();
      flushList();
      continue;
    }
    flushList();
    paragraph.push(line.trim());
  }
  flushParagraph();
  flushList();
  return out.join("");
}

/**
 * The review dialog's state, as ``InlineEditDialog`` takes it. Both hooks below
 * produce it, so a surface that streams in place and one that hands the work to
 * the Copilot show the *same* dialog — one review surface for every writing
 * surface.
 */
export type TInlineEditDialogProps = {
  isOpen: boolean;
  draft: string | null;
  isStreaming: boolean;
  error: string | null;
  /** True while the ``/ai`` free-form task is waiting on the user's prompt. */
  needsPrompt: boolean;
  /** The task the draft is for (``improve``, ``custom``, …), for the dialog's title. */
  task: string;
  /** Where the draft goes when accepted, e.g. "work item description". */
  targetLabel: string;
  /** The text the draft would replace, so the dialog can diff it. */
  original?: string;
  /** True when accepting appends instead of replacing (the ``continue`` task). */
  isAppend: boolean;
  /** Whether the dialog offers "Run in background" — the host has a Copilot panel. */
  canRunInBackground: boolean;
  onAccept: () => void;
  onDiscard: () => void;
  onTryAgain: (instruction?: string) => void;
  onPromptSubmit: (prompt: string) => void;
  /** Send the request to the Copilot panel instead of waiting here. */
  onRunInBackground: () => void;
};

/**
 * The host app's ``onInlineEdit`` handler. It opens the shared review dialog:
 * the ``custom`` (``/ai``) task asks for a prompt first, every other task
 * streams immediately. Accepting resolves the draft to HTML for the editor to
 * insert (or replaces it with the user's own edit); Discard cancels; "Run in
 * background" hands the request to the Copilot panel and resolves to null, so
 * the editor never moves and the person can keep writing.
 */
export function useInlineEdit(workspaceSlug: string) {
  const { t } = useTranslation();
  const { focus } = useCopilot();
  const copilotContextStore = useCopilotContextStore();
  const [isOpen, setIsOpen] = useState(false);
  const [draft, setDraft] = useState<string | null>(null);
  const [isStreaming, setIsStreaming] = useState(false);
  const [error, setError] = useState<string | null>(null);
  /** True while the ``custom`` task is waiting for the user's prompt. */
  const [needsPrompt, setNeedsPrompt] = useState(false);
  const resolveRef = useRef<((html: string | null) => void) | null>(null);
  const lastParamsRef = useRef<TInlineEditParams | null>(null);

  const startStream = useCallback(
    async (params: TInlineEditParams): Promise<void> => {
      setDraft(null);
      setError(null);
      setIsStreaming(true);
      lastParamsRef.current = params;

      let text = "";
      let streamError: string | null = null;
      try {
        await copilotService.streamInlineEdit(
          workspaceSlug,
          {
            task: params.task,
            prompt: params.prompt,
            selection: params.selection,
            document: params.document,
            tone: params.tone,
            language: params.language,
          },
          {
            onEvent: (event) => {
              if (event.type === "text_delta") {
                text += event.text;
                setDraft(text);
              } else if (event.type === "error") {
                streamError = event.message;
                setError(event.message);
              }
            },
          }
        );
      } catch (caught) {
        const message =
          typeof caught === "object" && caught && "error" in caught
            ? String((caught as { error: unknown }).error)
            : "The inline edit failed.";
        streamError = message;
        setError(message);
      } finally {
        setIsStreaming(false);
      }

      if (!text.trim() && !streamError) {
        setError("The model returned nothing.");
      }
    },
    [workspaceSlug]
  );

  const onInlineEdit = useCallback(
    (params: TInlineEditParams): Promise<string | null> => {
      setIsOpen(true);
      setDraft(null);
      setError(null);

      const stored: TInlineEditParams = { ...params };
      if (params.task === "custom" && !params.prompt?.trim()) {
        setNeedsPrompt(true);
        lastParamsRef.current = stored;
      } else {
        setNeedsPrompt(false);
        void startStream(stored);
      }

      return new Promise<string | null>((resolve) => {
        resolveRef.current = resolve;
      });
    },
    [startStream]
  );

  const submitPrompt = useCallback(
    (prompt: string) => {
      const params: TInlineEditParams = { ...(lastParamsRef.current ?? { task: "custom" }), prompt };
      setNeedsPrompt(false);
      void startStream(params);
    },
    [startStream]
  );

  const accept = useCallback(() => {
    const html = draft ? inlineEditMarkdownToHtml(draft) : null;
    resolveRef.current?.(html);
    resolveRef.current = null;
    setDraft(null);
    setIsOpen(false);
  }, [draft]);

  const discard = useCallback(() => {
    resolveRef.current?.(null);
    resolveRef.current = null;
    setDraft(null);
    setIsOpen(false);
  }, []);

  /**
   * Re-run the last request, optionally with a better instruction. A rewritten
   * instruction turns the request into the ``/ai`` free-form task, so "Try again
   * with…" needs no new task on the server.
   */
  const tryAgain = useCallback(
    (instruction?: string) => {
      const params = lastParamsRef.current;
      if (!params) return;
      const next: TInlineEditParams = instruction?.trim()
        ? { ...params, task: "custom", prompt: instruction.trim() }
        : params;
      void startStream(next);
    },
    [startStream]
  );

  /**
   * "Run in background": the panel takes the request and the editor stops
   * waiting. The text being edited rides as the panel's writing-surface context
   * (never the free-form selection, which a later click could overwrite), the
   * input is pre-filled with the ask, and the editor's own promise resolves to
   * null so nothing is inserted where the person used to be.
   */
  const runInBackground = useCallback(() => {
    const params = lastParamsRef.current;
    if (!params) return;
    const targetLabel = params.targetLabel?.trim() || DEFAULT_TARGET_LABEL;
    copilotContextStore.setWritingSurface({
      label: targetLabel,
      task: params.task,
      prompt: params.prompt,
      original: params.original ?? params.selection,
      document: params.document,
    });
    const target = copilotTargetFrom(copilotContextStore.payload as Record<string, unknown>);
    // The ask names the *entity* the person is writing in ("Handbook"), and the
    // surface ("the page body") as well, so either alone is unambiguous.
    const prompt =
      params.task === "custom" && params.prompt?.trim()
        ? params.prompt.trim()
        : copilotAskPrompt(
            t,
            target?.label ?? targetLabel,
            target?.type,
            params.task,
            target ? targetLabel : undefined
          );
    resolveRef.current?.(null);
    resolveRef.current = null;
    setDraft(null);
    setIsOpen(false);
    focus(prompt);
  }, [copilotContextStore, focus, t]);

  const lastParams = lastParamsRef.current;

  const dialogProps: TInlineEditDialogProps = useMemo(
    () => ({
      isOpen,
      draft,
      isStreaming,
      error,
      needsPrompt,
      task: lastParams?.task ?? "custom",
      targetLabel: lastParams?.targetLabel?.trim() || DEFAULT_TARGET_LABEL,
      original: lastParams?.original,
      isAppend: appendsToDocument(lastParams?.task ?? ""),
      canRunInBackground: lastParams?.allowBackground === true,
      onAccept: accept,
      onDiscard: discard,
      onTryAgain: tryAgain,
      onPromptSubmit: submitPrompt,
      onRunInBackground: runInBackground,
    }),
    [
      isOpen,
      draft,
      isStreaming,
      error,
      needsPrompt,
      lastParams,
      accept,
      discard,
      tryAgain,
      submitPrompt,
      runInBackground,
    ]
  );

  return { dialogProps, onInlineEdit };
}
