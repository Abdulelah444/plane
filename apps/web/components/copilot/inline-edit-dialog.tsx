/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
// plane imports
import { AiStar1Outline, RefreshOutline } from "@makeplane/propel/icons";
import { Button } from "@makeplane/propel/components/button";
import { cn } from "@plane/utils";

export type InlineEditDialogProps = {
  isOpen: boolean;
  draft: string | null;
  isStreaming: boolean;
  error: string | null;
  /** True while the ``/ai`` free-form task is waiting on the user's prompt. */
  needsPrompt: boolean;
  onAccept: () => void;
  onDiscard: () => void;
  onTryAgain: () => void;
  onPromptSubmit: (prompt: string) => void;
};

/**
 * The inline-edit draft dialog. For the ``/ai`` free-form task it first shows a
 * prompt box; for the fixed selection actions it streams straight away. The
 * streamed draft is shown before it is inserted, so accepting is the diff review.
 */
export function InlineEditDialog(props: InlineEditDialogProps) {
  const { isOpen, draft, isStreaming, error, needsPrompt, onAccept, onDiscard, onTryAgain, onPromptSubmit } = props;
  const [prompt, setPrompt] = useState("");
  const inputRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (isOpen) {
      setPrompt("");
      inputRef.current?.focus();
    }
  }, [isOpen, needsPrompt]);

  if (!isOpen) return null;

  return (
    <div className="fixed inset-0 z-[200] flex items-center justify-center bg-black/20 p-4">
      <div className="flex max-h-[80vh] w-full max-w-2xl flex-col overflow-hidden rounded-lg border border-subtle bg-surface-1 shadow-raised-200">
        <div className="flex items-center gap-2 border-b border-subtle px-4 py-3">
          <AiStar1Outline className="size-4 text-secondary" />
          <span className="text-body-sm-medium">AI draft</span>
        </div>

        {needsPrompt && (
          <div className="p-4">
            <textarea
              ref={inputRef}
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              placeholder="Describe what you want to write…"
              className="min-h-24 w-full resize-none rounded-md border border-subtle bg-surface-2 p-3 text-body-sm-regular outline-none placeholder:text-placeholder"
            />
            <div className="mt-3 flex justify-end gap-2">
              <Button variant="secondary" size="sm" stretch="auto" label="Cancel" onClick={onDiscard} />
              <Button
                variant="primary"
                size="sm"
                stretch="auto"
                label="Generate"
                disabled={!prompt.trim()}
                onClick={() => onPromptSubmit(prompt.trim())}
              />
            </div>
          </div>
        )}

        {(draft || isStreaming || error) && !needsPrompt && (
          <div className="vertical-scrollbar scrollbar-sm min-h-40 flex-1 overflow-y-auto p-4">
            {error ? (
              <p className="text-body-sm-regular text-danger-primary">{error}</p>
            ) : (
              <div className="prose-sm max-w-none prose">
                <ReactMarkdown remarkPlugins={[remarkGfm]}>{draft ?? ""}</ReactMarkdown>
              </div>
            )}
          </div>
        )}

        {(draft || error) && !needsPrompt && (
          <div className="flex items-center justify-between gap-2 border-t border-subtle px-4 py-3">
            <button
              type="button"
              className="flex items-center gap-1 rounded-sm p-1 text-body-xs-medium text-tertiary outline-none hover:bg-layer-1"
              onClick={onTryAgain}
              disabled={isStreaming}
            >
              <RefreshOutline className={cn("size-3.5", { "animate-spin": isStreaming })} />
              Try again
            </button>
            <div className="flex items-center gap-2">
              <Button variant="secondary" size="sm" stretch="auto" label="Discard" onClick={onDiscard} />
              <Button variant="primary" size="sm" stretch="auto" label="Accept" onClick={onAccept} disabled={!draft} />
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
