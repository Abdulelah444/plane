/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
import ReactMarkdown from "react-markdown";
import { useEffect, useMemo, useRef, useState } from "react";
import { useLocation } from "react-router";
// plane imports
import { Button } from "@makeplane/propel/components/button";
import { AiStar1Outline, CloseOutline, RefreshOutline } from "@makeplane/propel/icons";
import { cn } from "@plane/utils";
import type { TAICopilotToolResult } from "@plane/types";
// hooks
import { useCopilot } from "@/hooks/store/use-copilot";
import { useProject } from "@/hooks/store/use-project";
import { useRouterParams } from "@/hooks/store/use-router-params";

type Props = {
  workspaceSlug: string;
  /** Optional entity the copilot is looking at, e.g. the open work item. */
  context?: Record<string, unknown>;
};

/**
 * Actions that cannot be undone. They are rendered as a separate red card with
 * its own wording, so a destructive change is never mistaken for a normal edit.
 */
const DESTRUCTIVE_ACTIONS = new Set(["delete_work_item", "archive_work_item"]);

const TOOL_LABELS: Record<string, string> = {
  search_work_items: "searched work items",
  get_work_item: "read a work item",
  list_projects: "listed the projects",
  get_project_context: "read the project's context",
  search_pages: "searched pages",
};

/** A short human summary of a read-tool result, e.g. "3 work items". */
function summarizeResult(result: Record<string, unknown>): string {
  if (result.error) return String(result.error);
  for (const key of ["projects", "work_items", "pages", "modules", "states"]) {
    const value = result[key];
    if (Array.isArray(value)) return `${value.length} ${key.replace("_", " ")}`;
  }
  const project = result.project;
  if (typeof project === "object" && project !== null && "name" in project) {
    return `context for ${String((project as Record<string, unknown>).name)}`;
  }
  return "looked it up";
}

export const CopilotPanel = observer(function CopilotPanel(props: Props) {
  const { workspaceSlug, context } = props;
  const {
    isOpen,
    toggle,
    turns,
    isStreaming,
    send,
    approve,
    reject,
    cancel,
    loadSession,
    newChat,
    workspaceSlug: loadedFor,
  } = useCopilot();
  const [input, setInput] = useState("");
  const scrollRef = useRef<HTMLDivElement>(null);
  const location = useLocation();
  // Current project context: the panel is at the workspace layout, so read the
  // project from the route so the copilot knows where the user is looking.
  const { projectId } = useRouterParams();
  const { getProjectById } = useProject();

  const projectContext = useMemo(() => {
    if (!projectId) return undefined;
    const project = getProjectById(projectId);
    if (!project) return { project_id: projectId };
    return { project: { id: project.id, name: project.name, identifier: project.identifier } };
  }, [projectId, getProjectById]);
  const effectiveContext = useMemo(() => ({ ...context, ...projectContext }), [context, projectContext]);

  // Persisted history is per-workspace; load it when the panel opens for a
  // workspace it has not yet loaded (and reload if the workspace changes).
  useEffect(() => {
    if (isOpen && loadedFor !== workspaceSlug) {
      void loadSession(workspaceSlug);
    }
  }, [isOpen, loadedFor, workspaceSlug, loadSession]);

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
    await send(workspaceSlug, value, effectiveContext);
  };

  const handleNewChat = async () => {
    if (turns.length > 0 && !window.confirm("Start a new chat? This conversation is cleared.")) return;
    setInput("");
    await newChat(workspaceSlug);
  };

  return (
    <>
      {/* Backdrop — fades in, clicking outside the panel closes it. */}
      <div
        aria-hidden="true"
        className={cn(
          "fixed inset-0 z-40 bg-black/40 transition-opacity duration-200",
          isOpen ? "opacity-100" : "pointer-events-none opacity-0"
        )}
        onClick={() => toggle(false)}
      />

      {/* Floating trigger — hidden while the panel is open. */}
      <button
        type="button"
        onClick={() => toggle(true)}
        aria-label="Open copilot"
        className={cn(
          "copilot-fab shadow-lg fixed right-6 bottom-6 z-40 flex items-center gap-2 rounded-full border border-subtle bg-layer-1 px-4 py-2 text-body-sm-medium text-primary transition-opacity duration-200 hover:bg-layer-2",
          isOpen ? "pointer-events-none opacity-0" : "opacity-100"
        )}
      >
        <AiStar1Outline className="size-4" />
        Copilot
      </button>

      {/* Slide-over panel — full height, slides in from the right. */}
      <aside
        aria-hidden={!isOpen}
        className={cn(
          "shadow-xl fixed top-0 right-0 z-50 flex h-full w-[min(420px,100vw)] flex-col border-l border-subtle bg-surface-1 transition-transform duration-200 ease-out",
          isOpen ? "translate-x-0" : "pointer-events-none translate-x-full"
        )}
      >
        <header className="flex items-center justify-between border-b border-subtle px-4 py-3">
          <div className="flex items-center gap-2">
            <AiStar1Outline className="size-4 text-accent-primary" />
            <span className="text-body-sm-medium text-primary">Copilot</span>
          </div>
          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={() => void handleNewChat()}
              className="grid size-6 place-items-center rounded-sm text-tertiary hover:bg-layer-1"
              aria-label="New chat"
              title="New chat"
            >
              <RefreshOutline className="size-4" />
            </button>
            <button
              type="button"
              onClick={() => toggle(false)}
              className="grid size-6 place-items-center rounded-sm text-tertiary hover:bg-layer-1"
              aria-label="Close copilot"
            >
              <CloseOutline className="size-4" />
            </button>
          </div>
        </header>

        <div ref={scrollRef} className="flex min-h-0 grow flex-col gap-4 overflow-y-auto px-4 py-4">
          {turns.length === 0 && (
            <p className="text-body-sm-regular text-tertiary">
              Ask about work items, summarize a project, or ask me to create something. I ask before changing anything.
            </p>
          )}

          {turns.map((turn) => (
            <div
              key={turn.id}
              className={cn("flex flex-col gap-2", turn.role === "user" ? "items-end" : "items-start")}
            >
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

              {turn.toolResults.length > 0 && (
                <details className="w-full rounded-md border border-subtle bg-layer-1/50 px-2 py-1.5">
                  <summary className="cursor-pointer text-caption-sm-regular text-tertiary">
                    Looked up {turn.toolResults.length} thing{turn.toolResults.length === 1 ? "" : "s"}
                  </summary>
                  <ul className="mt-1 flex flex-col gap-1 pl-1">
                    {turn.toolResults.map((result: TAICopilotToolResult) => (
                      <li key={result.id} className="text-caption-sm-regular text-secondary">
                        {TOOL_LABELS[result.tool] ?? result.tool}:{" "}
                        <span className={cn(result.result.error ? "text-danger-primary" : "text-tertiary")}>
                          {summarizeResult(result.result)}
                        </span>
                      </li>
                    ))}
                  </ul>
                </details>
              )}

              {turn.actions.map((action) => {
                // A destructive action gets its own card: red, explicit, and
                // never bundled with a normal approval.
                const destructive = DESTRUCTIVE_ACTIONS.has(action.tool);
                return (
                  <div
                    key={action.id}
                    className={
                      destructive
                        ? "w-full rounded-md border border-danger-strong bg-danger-subtle/50 p-3"
                        : "w-full rounded-md border border-subtle p-3"
                    }
                  >
                    {destructive && (
                      <p className="mb-1 flex items-center gap-1.5 text-caption-md-medium text-danger-primary">
                        <span aria-hidden>⚠</span> This cannot be undone
                      </p>
                    )}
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
                          variant={destructive ? "danger" : "primary"}
                          size="md"
                          stretch="auto"
                          label={destructive ? "Approve anyway" : "Approve"}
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
                        {action.status === "failed" &&
                          (action.error ?? "Could not apply. Check permissions or try again.")}
                      </p>
                    )}
                  </div>
                );
              })}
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
            {isStreaming ? (
              <Button variant="secondary" size="md" stretch="auto" label="Stop" onClick={cancel} />
            ) : (
              <Button
                variant="primary"
                size="md"
                stretch="auto"
                label="Send"
                onClick={() => void handleSend()}
                disabled={!input.trim()}
              />
            )}
          </div>
        </div>
      </aside>
    </>
  );
});
