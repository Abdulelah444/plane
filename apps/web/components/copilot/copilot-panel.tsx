/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
import ReactMarkdown from "react-markdown";
import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { Link, useLocation } from "react-router";
// plane imports
import { Button } from "@makeplane/propel/components/button";
import {
  AiStar1Outline,
  ChevronLeftOutline,
  CloseOutline,
  HistoryOutline,
  RefreshOutline,
} from "@makeplane/propel/icons";
import { EUserPermissions, EUserPermissionsLevel } from "@plane/constants";
import { cn, renderFormattedDate } from "@plane/utils";
import type { TAICopilotToolResult } from "@plane/types";
// hooks
import { useAIStatus } from "@/hooks/use-ai-status";
import { useCopilot } from "@/hooks/store/use-copilot";
import { useCopilotEntityContext } from "@/hooks/store/use-copilot-entity-context";
import { useProject } from "@/hooks/store/use-project";
import { useRouterParams } from "@/hooks/store/use-router-params";
import { useUserPermissions } from "@/hooks/store/user";
import { CopilotActions } from "./copilot-actions";
import { CopilotReadResultChips } from "./copilot-result";
import { copilotSuggestions } from "./copilot-suggestions";

type Props = {
  workspaceSlug: string;
  /** Optional entity the copilot is looking at, e.g. the open work item. */
  context?: Record<string, unknown>;
};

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
    isApplyingDecision,
    send,
    cancel,
    retry,
    loadSession,
    newChat,
    listHistory,
    openSession,
    sessions,
    isLoadingHistory,
    entityContext,
    suggestedPrompt,
    workspaceSlug: loadedFor,
  } = useCopilot();
  const [input, setInput] = useState("");
  // Which pane the panel shows: the live chat or the past-chats history list.
  const [view, setView] = useState<"chat" | "history">("chat");
  const scrollRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  // Refs for the dialog itself and the floating trigger, so focus can move into
  // the panel on open and back to the FAB on close.
  const panelRef = useRef<HTMLElement>(null);
  const fabRef = useRef<HTMLButtonElement>(null);
  const location = useLocation();
  // Current project context: the panel is at the workspace layout, so read the
  // project from the route so the copilot knows where the user is looking.
  const { projectId } = useRouterParams();
  const { getProjectById } = useProject();
  // The open entity (work item / page / module) derived from the route, so the
  // copilot knows what the user is looking at and not just which project.
  const routeEntityContext = useCopilotEntityContext();

  // Guests (workspace viewers) must never see the copilot: every copilot
  // endpoint requires ADMIN/MEMBER, so the button is hidden entirely rather
  // than mounting a chat that would only error when they send.
  const { allowPermissions } = useUserPermissions();
  const isCopilotMember = allowPermissions(
    [EUserPermissions.ADMIN, EUserPermissions.MEMBER],
    EUserPermissionsLevel.WORKSPACE,
    workspaceSlug
  );
  // The copilot runs only on the user's own provider, so the panel preflights
  // on this instead of erroring mid-chat after the user has typed a question.
  const { isLoading: isProviderStatusLoading, isPersonalProviderConfigured } = useAIStatus();
  const setupRequired = !isProviderStatusLoading && !isPersonalProviderConfigured;

  const projectContext = useMemo(() => {
    if (!projectId) return undefined;
    const project = getProjectById(projectId);
    if (!project) return { project_id: projectId };
    return { project: { id: project.id, name: project.name, identifier: project.identifier } };
  }, [projectId, getProjectById]);
  // The context merges, later sources winning on key collisions: the layout's
  // ``context`` prop, then the open entity derived from the route, then the
  // explicit "Ask copilot about this" focus, then the project (always present,
  // distinct keys).
  const effectiveContext = useMemo(
    () => ({ ...context, ...routeEntityContext, ...entityContext, ...projectContext }),
    [context, routeEntityContext, entityContext, projectContext]
  );
  // Example prompts for the empty state, contextual to the open entity so the
  // blank chat hints at what the copilot can reach.
  const suggestions = useMemo(() => copilotSuggestions(effectiveContext), [effectiveContext]);
  // Past chats are the archived sessions; the active chat stays in the main view.
  const pastChats = useMemo(() => sessions.filter((session) => session.is_archived), [sessions]);

  // Persisted history is per-workspace; load it when the panel opens for a
  // workspace it has not yet loaded (and reload if the workspace changes).
  useEffect(() => {
    if (isOpen && loadedFor !== workspaceSlug) {
      void loadSession(workspaceSlug);
    }
  }, [isOpen, loadedFor, workspaceSlug, loadSession]);

  // A "Ask copilot about this" entry point injects a ready-made prompt; pick it
  // up into the input when the panel opens and drop it so it does not resurface
  // on later opens.
  useEffect(() => {
    if (suggestedPrompt) {
      setInput(suggestedPrompt);
    }
  }, [suggestedPrompt]);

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

  // The panel is a modal dialog: on open focus moves in (to the textarea when
  // it is rendered, else the panel itself), and on close it returns to the FAB.
  // Track the previous state so this never steals focus on first mount.
  const wasOpen = useRef(isOpen);
  useEffect(() => {
    if (isOpen && !wasOpen.current) {
      (inputRef.current ?? panelRef.current)?.focus();
    } else if (!isOpen && wasOpen.current) {
      fabRef.current?.focus();
    }
    wasOpen.current = isOpen;
  }, [isOpen]);

  // Esc closes the dialog; the handler lives on the panel so keys pressed in
  // any of its controls bubble here.
  const handlePanelKeyDown = (e: KeyboardEvent) => {
    if (e.key === "Escape") {
      e.preventDefault();
      toggle(false);
    }
  };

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

  // A suggested prompt pre-fills the input (following the panel's own
  // ``suggestedPrompt`` convention) and focuses it, so the user reviews the ask
  // before it runs — the copilot still asks before it changes anything.
  const applySuggestion = (suggestion: string) => {
    setInput(suggestion);
    inputRef.current?.focus();
  };

  const handleNewChat = async () => {
    // Non-destructive: the current chat is archived, not cleared, so it stays
    // in the history list and can be reopened.
    setInput("");
    setView("chat");
    await newChat(workspaceSlug);
    // Refresh history so the chat just archived appears on the next open.
    void listHistory(workspaceSlug);
  };

  const handleOpenHistory = () => {
    setView("history");
    void listHistory(workspaceSlug);
  };

  const handleOpenPastChat = async (sessionId: string) => {
    setInput("");
    setView("chat");
    await openSession(workspaceSlug, sessionId);
  };

  // All hooks above must run unconditionally; the membership gate only decides
  // whether to render anything, never how many hooks run.
  if (!isCopilotMember) return null;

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
        ref={fabRef}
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

      {/* Slide-over panel — full height, slides in from the right. Treat it as a
          modal dialog: ``inert`` when closed so its hidden controls leave the
          tab order, focus is managed on open/close, and Esc closes it. */}
      <aside
        ref={panelRef}
        role="dialog"
        aria-modal={isOpen}
        aria-label="Copilot"
        aria-hidden={!isOpen}
        inert={!isOpen}
        tabIndex={-1}
        onKeyDown={handlePanelKeyDown}
        className={cn(
          "shadow-xl fixed top-0 right-0 z-50 flex h-full w-[min(420px,100vw)] flex-col border-l border-subtle bg-surface-1 transition-transform duration-200 ease-out",
          isOpen ? "translate-x-0" : "pointer-events-none translate-x-full"
        )}
      >
        <header className="flex items-center justify-between border-b border-subtle px-4 py-3">
          {view === "history" ? (
            <>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => setView("chat")}
                  className="grid size-6 place-items-center rounded-sm text-tertiary hover:bg-layer-1"
                  aria-label="Back to chat"
                  title="Back to chat"
                >
                  <ChevronLeftOutline className="size-4" />
                </button>
                <span className="text-body-sm-medium text-primary">History</span>
              </div>
              <button
                type="button"
                onClick={() => toggle(false)}
                className="grid size-6 place-items-center rounded-sm text-tertiary hover:bg-layer-1"
                aria-label="Close copilot"
              >
                <CloseOutline className="size-4" />
              </button>
            </>
          ) : (
            <>
              <div className="flex items-center gap-2">
                <AiStar1Outline className="size-4 text-accent-primary" />
                <span className="text-body-sm-medium text-primary">Copilot</span>
              </div>
              <div className="flex items-center gap-1">
                <button
                  type="button"
                  onClick={handleOpenHistory}
                  className="grid size-6 place-items-center rounded-sm text-tertiary hover:bg-layer-1"
                  aria-label="Chat history"
                  title="Chat history"
                >
                  <HistoryOutline className="size-4" />
                </button>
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
            </>
          )}
        </header>

        <div ref={scrollRef} className="flex min-h-0 grow flex-col gap-4 overflow-y-auto px-4 py-4">
          {view === "history" ? (
            <div className="flex flex-col gap-1.5">
              {isLoadingHistory ? (
                <p className="text-body-sm-regular text-tertiary">Loading past chats…</p>
              ) : pastChats.length === 0 ? (
                <p className="text-body-sm-regular text-tertiary">
                  No past chats yet. Starting a new chat archives this one here, where you can reopen it any time.
                </p>
              ) : (
                pastChats.map((session) => (
                  <button
                    key={session.id}
                    type="button"
                    onClick={() => void handleOpenPastChat(session.id)}
                    className="flex flex-col gap-0.5 rounded-md border border-subtle bg-layer-1 px-3 py-2 text-left transition-colors hover:border-accent-strong"
                  >
                    <span className="flex items-center justify-between gap-2">
                      <span className="truncate text-body-sm-medium text-primary">{session.title}</span>
                      <span className="shrink-0 text-caption-sm-regular text-tertiary">
                        {renderFormattedDate(session.updated_at)}
                      </span>
                    </span>
                    <span className="truncate text-body-sm-regular text-tertiary">{session.preview}</span>
                  </button>
                ))
              )}
            </div>
          ) : setupRequired ? (
            <div className="flex grow flex-col items-center justify-center gap-3 py-8 text-center">
              <AiStar1Outline className="size-6 text-accent-primary" />
              <p className="text-body-sm-medium text-primary">The copilot needs your own AI provider.</p>
              <p className="text-body-sm-regular text-tertiary">
                Connect a provider to use the copilot with your own keys. Keys are encrypted and never shared.
              </p>
              <Link
                to="/settings/profile/ai-providers/"
                className="text-body-sm-medium text-accent-primary hover:underline"
              >
                Add an AI provider
              </Link>
            </div>
          ) : (
            <>
              {turns.length === 0 && (
                <div className="flex flex-col gap-3">
                  <p className="text-body-sm-regular text-tertiary">
                    Ask about work items, summarize a project, or ask me to create something. I ask before changing
                    anything.
                  </p>
                  <div className="flex flex-col gap-1.5">
                    {suggestions.map((suggestion) => (
                      <button
                        key={suggestion}
                        type="button"
                        onClick={() => applySuggestion(suggestion)}
                        className="group flex items-center justify-between gap-2 rounded-md border border-subtle bg-layer-1 px-3 py-2 text-left text-body-sm-regular text-secondary transition-colors hover:border-accent-strong hover:text-primary"
                      >
                        <span>{suggestion}</span>
                        <span aria-hidden className="text-tertiary transition-colors group-hover:text-accent-primary">
                          →
                        </span>
                      </button>
                    ))}
                  </div>
                </div>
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
                    {turn.role === "assistant" && turn.steps.length > 0 && (
                      <ul className="mb-2 flex flex-col gap-0.5">
                        {turn.steps.map((step) => (
                          <li key={step.id} className="flex items-center gap-1.5 text-caption-sm-regular text-tertiary">
                            <span
                              aria-hidden
                              className="inline-block size-1.5 animate-pulse rounded-full bg-accent-primary"
                            />
                            {step.text}
                          </li>
                        ))}
                      </ul>
                    )}
                    {turn.role === "assistant" ? (
                      <div className="prose-sm max-w-none [&_code]:rounded [&_code]:bg-layer-2 [&_code]:px-1 [&_ol]:list-decimal [&_ol]:pl-4 [&_ul]:list-disc [&_ul]:pl-4">
                        <ReactMarkdown>
                          {turn.content || (turn.state === "streaming" && turn.steps.length === 0 ? "…" : "")}
                        </ReactMarkdown>
                      </div>
                    ) : (
                      <span className="whitespace-pre-wrap">{turn.content}</span>
                    )}
                  </div>

                  {turn.role === "assistant" && turn.state === "error" && (
                    <div className="flex w-full items-center gap-2 rounded-md border border-danger-strong bg-danger-subtle/50 px-3 py-2">
                      <p className="grow text-caption-sm-regular text-danger-primary">
                        {turn.error ?? "The copilot could not respond."}
                      </p>
                      <Button
                        variant="secondary"
                        size="md"
                        stretch="auto"
                        label="Retry"
                        onClick={() => void retry(workspaceSlug, turn.id)}
                        disabled={isStreaming || isApplyingDecision}
                      />
                    </div>
                  )}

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
                            <CopilotReadResultChips
                              workspaceSlug={workspaceSlug}
                              tool={result.tool}
                              result={result.result}
                              arguments={result.arguments}
                            />
                          </li>
                        ))}
                      </ul>
                    </details>
                  )}

                  {turn.actions.length > 0 && <CopilotActions workspaceSlug={workspaceSlug} actions={turn.actions} />}
                </div>
              ))}
            </>
          )}
        </div>

        {view === "chat" && (
          <div className="border-t border-subtle p-3">
            {setupRequired ? (
              <div className="flex items-center justify-between">
                <span className="text-caption-sm-regular text-tertiary">Add a provider to start chatting.</span>
                <Link
                  to="/settings/profile/ai-providers/"
                  className="text-body-sm-medium text-accent-primary hover:underline"
                >
                  Open settings
                </Link>
              </div>
            ) : (
              <>
                <textarea
                  ref={inputRef}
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
                  <span className="text-caption-sm-regular text-tertiary">
                    {isStreaming || isApplyingDecision ? "Working…" : "Enter to send · Shift+Enter for a new line"}
                  </span>
                  {isStreaming || isApplyingDecision ? (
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
              </>
            )}
          </div>
        )}
      </aside>
    </>
  );
});
