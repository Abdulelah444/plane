/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useCallback, useRef, useState } from "react";
// plane imports
import { AICopilotService } from "@plane/services";
import type { TInlineEditParams } from "@plane/editor";

const copilotService = new AICopilotService();

const escapeHtml = (text: string) => text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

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

type StoredParams = TInlineEditParams;

/**
 * The host app's ``onInlineEdit`` handler. It opens a draft dialog: the ``custom``
 * (``/ai``) task asks for a prompt first, every other task streams immediately.
 * The stream resolves to the accepted HTML (or null on discard); Try again re-runs
 * the last request.
 */
export function useInlineEdit(workspaceSlug: string) {
  const [isOpen, setIsOpen] = useState(false);
  const [draft, setDraft] = useState<string | null>(null);
  const [isStreaming, setIsStreaming] = useState(false);
  const [error, setError] = useState<string | null>(null);
  /** True while the ``custom`` task is waiting for the user's prompt. */
  const [needsPrompt, setNeedsPrompt] = useState(false);
  const resolveRef = useRef<((html: string | null) => void) | null>(null);
  const lastParamsRef = useRef<StoredParams | null>(null);

  const startStream = useCallback(
    async (params: StoredParams): Promise<void> => {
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

      const stored: StoredParams = { ...params };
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
      const params: StoredParams = { ...(lastParamsRef.current ?? { task: "custom" }), prompt };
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

  const tryAgain = useCallback(() => {
    const params = lastParamsRef.current;
    if (params) void startStream(params);
  }, [startStream]);

  return {
    dialogProps: {
      isOpen,
      draft,
      isStreaming,
      error,
      needsPrompt,
      onAccept: accept,
      onDiscard: discard,
      onTryAgain: tryAgain,
      onPromptSubmit: submitPrompt,
    },
    onInlineEdit,
  };
}
