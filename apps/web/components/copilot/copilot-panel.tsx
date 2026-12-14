/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
import ReactMarkdown from "react-markdown";
import { useEffect, useRef, useState } from "react";
import { useLocation } from "react-router";
// plane imports
import { Button } from "@makeplane/propel/components/button";
import { AiStar1Outline, CloseOutline } from "@makeplane/propel/icons";
import { cn } from "@plane/utils";
// hooks
import { useCopilot } from "@/hooks/store/use-copilot";

type Props = {
  workspaceSlug: string;
  /** Optional entity the copilot is looking at, e.g. the open work item. */
  context?: Record<string, unknown>;
};

export const CopilotPanel = observer(function CopilotPanel(props: Props) {
  const { workspaceSlug, context } = props;
  const { isOpen, toggle, turns, isStreaming, send, approve, reject } = useCopilot();
  const [input, setInput] = useState("");
  const scrollRef = useRef<HTMLDivElement>(null);
  const location = useLocation();

  // The panel is fixed-positioned, so it survives navigation. On mobile that
  // means pressing back leaves it covering the new screen. Collapse it
  // whenever the route changes; the conversation stays in the store.
  const previousPathname = useRef(location.pathname);
  useEffect(() => {
    if (previousPathname.current !== location.pathname) {
      previousPathname.current = location.pathname;
      toggle(false);
    }
  }, [location.pathname, toggle]);

  // Follow the stream unless the user has scrolled up to read something.
  useEffect(() => {
    const element = scrollRef.current;
    if (!element) return;
    const nearBottom = element.scrollHeight - element.scrollTop - element.clientHeight < 120;
    if (nearBottom) element.scrollTo({ top: element.scrollHeight });
  }, [turns, isStreaming]);

  const handleSend = async () => {
    const value = input.trim();
    if (!value || isStreaming) return;
    setInput("");
    await send(workspaceSlug, value, context);
  };

  if (!isOpen) {
    return (
      <button
        type="button"
        onClick={() => toggle(true)}
        className="shadow-lg fixed right-6 bottom-6 z-40 flex items-center gap-2 rounded-full border border-subtle bg-layer-1 px-4 py-2 text-body-sm-medium text-primary hover:bg-layer-2"
      >
        <AiStar1Outline className="size-4" />
        Copilot
      </button>
    );
  }

  return (
    <aside className="shadow-xl fixed right-0 bottom-0 z-40 flex h-[min(720px,90vh)] w-[min(420px,100vw)] flex-col border-l border-subtle bg-surface-1">
      <header className="flex items-center justify-between border-b border-subtle px-4 py-3">
        <div className="flex items-center gap-2">
          <AiStar1Outline className="size-4 text-accent-primary" />
          <span className="text-body-sm-medium text-primary">Copilot</span>
        </div>
        <button
          type="button"
          onClick={() => toggle(false)}
          className="grid size-6 place-items-center rounded-sm text-tertiary hover:bg-layer-1"
          aria-label="Close copilot"
        >
          <CloseOutline className="size-4" />
        </button>
      </header>

      <div ref={scrollRef} className="flex min-h-0 grow flex-col gap-4 overflow-y-auto px-4 py-4">
        {turns.length === 0 && (
          <p className="text-body-sm-regular text-tertiary">
            Ask about work items, summarize a project, or ask me to create something. I ask before changing anything.
          </p>
        )}

        {turns.map((turn) => (
          <div key={turn.id} className={cn("flex flex-col gap-2", turn.role === "user" ? "items-end" : "items-start")}>
            <div
              className={cn(
                "max-w-full rounded-md px-3 py-2 text-body-sm-regular",
                turn.role === "user" ? "bg-accent-subtle text-primary" : "bg-layer-1 text-primary"
              )}
            >
              {turn.role === "assistant" ? (
                <div className="prose-sm max-w-none [&_code]:rounded [&_code]:bg-layer-2 [&_code]:px-1 [&_ol]:list-decimal [&_ol]:pl-4 [&_ul]:list-disc [&_ul]:pl-4">
                  <ReactMarkdown>{turn.content || (turn.state === "streaming" ? "…" : "")}</ReactMarkdown>
                </div>
              ) : (
                <span className="whitespace-pre-wrap">{turn.content}</span>
              )}
            </div>

            {turn.actions.map((action) => (
              <div key={action.id} className="w-full rounded-md border border-subtle p-3">
                <p className="text-body-sm-medium text-primary">{action.description}</p>
                <details className="mt-1">
                  <summary className="cursor-pointer text-caption-sm-regular text-tertiary">Details</summary>
                  <pre className="mt-1 max-h-40 overflow-auto rounded-sm bg-layer-2 p-2 text-caption-sm-regular text-secondary">
                    {JSON.stringify(action.arguments, null, 2)}
                  </pre>
                </details>
                {action.status === "pending" ? (
                  <div className="mt-2 flex items-center gap-2">
                    <Button
                      variant="primary"
                      size="md"
                      stretch="auto"
                      label="Approve"
                      onClick={() => void approve(workspaceSlug, action.id)}
                    />
                    <Button
                      variant="secondary"
                      size="md"
                      stretch="auto"
                      label="Reject"
                      onClick={() => reject(action.id)}
                    />
                  </div>
                ) : (
                  <p
                    className={cn(
                      "mt-2 text-caption-sm-regular",
                      action.status === "failed" ? "text-danger-primary" : "text-tertiary"
                    )}
                  >
                    {action.status === "approved" && "Approved and applied."}
                    {action.status === "rejected" && "Rejected."}
                    {action.status === "failed" && "Could not apply. Check permissions or try again."}
                  </p>
                )}
              </div>
            ))}
          </div>
        ))}
      </div>

      <div className="border-t border-subtle p-3">
        <textarea
          className="min-h-16 w-full resize-none rounded-sm border border-subtle bg-layer-2 p-2 text-body-sm-regular text-primary outline-none focus:border-accent-strong"
          placeholder="Ask the copilot…"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              void handleSend();
            }
          }}
        />
        <div className="mt-2 flex items-center justify-between">
          <span className="text-caption-sm-regular text-tertiary">Enter to send · Shift+Enter for a new line</span>
          <Button
            variant="primary"
            size="md"
            stretch="auto"
            label={isStreaming ? "Working…" : "Send"}
            onClick={() => void handleSend()}
            disabled={isStreaming || !input.trim()}
          />
        </div>
      </div>
    </aside>
  );
});
