/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { action, makeObservable, observable, runInAction } from "mobx";
// plane imports
import { AICopilotService } from "@plane/services";
import type { TAICopilotAction, TAICopilotMessage, TAICopilotToolResult } from "@plane/types";

const copilotService = new AICopilotService();

export type TCopilotMessageState = "complete" | "streaming" | "error";

/**
 * A small piece of context the copilot is working with, attached by an inline
 * action (e.g. "Ask Copilot" on a selection) and shown as a removable chip above
 * the composer. Its payload is sent under its own key on the next turn, so it
 * never reaches the model mixed into the document text.
 */
export type TCopilotContextChip = {
  id: string;
  kind: "text" | "work_item";
  /** Short label shown on the chip, e.g. the item identifier or a truncated quote. */
  label: string;
  /** Merged into the request context under its own key. */
  payload: Record<string, unknown>;
};

export type TCopilotTurn = TAICopilotMessage & {
  id: string;
  state: TCopilotMessageState;
  /** Write actions the model proposed during this assistant turn. */
  actions: (TAICopilotAction & {
    status: "pending" | "approved" | "rejected" | "failed";
    /** The backend's error message when a write failed, shown verbatim. */
    error?: string;
  })[];
  /** Read-tool lookups the model made, shown for transparency. */
  toolResults: TAICopilotToolResult[];
};

export interface ICopilotStore {
  isOpen: boolean;
  isStreaming: boolean;
  turns: TCopilotTurn[];
  abortController: AbortController | null;
  /** Which workspace the loaded/active conversation belongs to. */
  workspaceSlug: string | null;
  isLoadingSession: boolean;
  /** Context chips attached by inline actions (e.g. "Ask Copilot" on a selection). */
  contextChips: TCopilotContextChip[];

  toggle: (value?: boolean) => void;
  reset: () => void;
  /** Attach context chips, replacing any already present with the same id. */
  attachContextChips: (chips: TCopilotContextChip[]) => void;
  /** Remove one context chip. */
  removeContextChip: (id: string) => void;
  /** Abort the in-flight model turn, keeping whatever text arrived. */
  cancel: () => void;
  send: (workspaceSlug: string, content: string, context?: Record<string, unknown>) => Promise<void>;
  approve: (workspaceSlug: string, actionId: string, argumentsOverride?: Record<string, unknown>) => Promise<void>;
  reject: (actionId: string) => void;
  loadSession: (workspaceSlug: string) => Promise<void>;
  newChat: (workspaceSlug: string) => Promise<void>;
}

export class CopilotStore implements ICopilotStore {
  isOpen = false;
  isStreaming = false;
  turns: TCopilotTurn[] = [];
  abortController: AbortController | null = null;
  workspaceSlug: string | null = null;
  isLoadingSession = false;
  contextChips: TCopilotContextChip[] = [];

  constructor() {
    makeObservable(this, {
      isOpen: observable,
      isStreaming: observable,
      turns: observable,
      abortController: observable.ref,
      workspaceSlug: observable,
      isLoadingSession: observable,
      contextChips: observable,
      toggle: action,
      reset: action,
      attachContextChips: action,
      removeContextChip: action,
      cancel: action,
      send: action,
      approve: action,
      reject: action,
      loadSession: action,
      newChat: action,
    });
  }

  toggle = (value?: boolean) => {
    this.isOpen = value ?? !this.isOpen;
  };

  reset = () => {
    this.abortController?.abort();
    this.abortController = null;
    this.turns = [];
    this.contextChips = [];
    this.isStreaming = false;
  };

  attachContextChips = (chips: TCopilotContextChip[]) => {
    const byId = new Map(this.contextChips.map((chip) => [chip.id, chip]));
    for (const chip of chips) byId.set(chip.id, chip);
    this.contextChips = Array.from(byId.values());
  };

  removeContextChip = (id: string) => {
    this.contextChips = this.contextChips.filter((chip) => chip.id !== id);
  };

  cancel = () => {
    this.abortController?.abort();
  };

  private findAction = (actionId: string) => {
    for (const turn of this.turns) {
      const found = turn.actions.find((candidate) => candidate.id === actionId);
      if (found) return found;
    }
    return undefined;
  };

  private history = (): TAICopilotMessage[] =>
    this.turns
      // Only completed turns carry context worth replaying; a failed turn is
      // dropped so it cannot poison later requests.
      .filter((turn) => turn.state !== "error")
      .map((turn) => ({ role: turn.role, content: turn.content }))
      .filter((message) => message.content.trim().length > 0);

  /**
   * Read-tool results from completed turns, replayed so a follow-up question
   * about an item already read does not re-fetch it. The server compacts and
   * trims this to the token budget.
   */
  private readMemory = (): { tool: string; result: Record<string, unknown> }[] =>
    this.turns
      .filter((turn) => turn.role === "assistant" && turn.state === "complete")
      .flatMap((turn) => turn.toolResults.map((entry) => ({ tool: entry.tool, result: entry.result })));

  send = async (workspaceSlug: string, content: string, context?: Record<string, unknown>) => {
    if (this.isStreaming || !content.trim()) return;

    const userTurn: TCopilotTurn = {
      id: `user-${Date.now()}`,
      role: "user",
      content: content.trim(),
      state: "complete",
      actions: [],
      toolResults: [],
    };
    const history = [...this.history(), { role: "user" as const, content: content.trim() }];
    const read_memory = this.readMemory();
    // Context chips ride along on every turn as their own keys, separate from
    // whatever route/project context the panel supplied.
    const chipContext: Record<string, unknown> = {};
    for (const chip of this.contextChips) Object.assign(chipContext, chip.payload);

    const assistantTurn: TCopilotTurn = {
      id: `assistant-${Date.now()}`,
      role: "assistant",
      content: "",
      state: "streaming",
      actions: [],
      toolResults: [],
    };

    this.turns = [...this.turns, userTurn, assistantTurn];
    this.isStreaming = true;
    const controller = new AbortController();
    this.abortController = controller;

    try {
      await copilotService.streamCopilotTurn(
        workspaceSlug,
        { messages: history, context: { ...context, ...chipContext }, read_memory },
        {
          signal: controller.signal,
          onEvent: (event) => {
            // Mutating a turn in place keeps object identity stable so the
            // message list does not remount on every token.
            const turn = this.turns.find((candidate) => candidate.id === assistantTurn.id);
            if (!turn) return;

            if (event.type === "text_delta") {
              turn.content += event.text;
            } else if (event.type === "tool_call_proposed") {
              turn.actions.push({ ...event.action, status: "pending" });
            } else if (event.type === "tool_result") {
              turn.toolResults.push({ id: `${event.tool}-${Date.now()}`, tool: event.tool, result: event.result });
            } else if (event.type === "error") {
              turn.state = "error";
              turn.content += `\n\n_${event.message}_`;
            } else if (event.type === "done") {
              turn.state = "complete";
            }
          },
        }
      );
      runInAction(() => {
        const turn = this.turns.find((candidate) => candidate.id === assistantTurn.id);
        if (turn && turn.state === "streaming") turn.state = "complete";
      });
    } catch (caught) {
      const aborted = caught instanceof DOMException && caught.name === "AbortError";
      runInAction(() => {
        const turn = this.turns.find((candidate) => candidate.id === assistantTurn.id);
        if (turn) {
          if (aborted) {
            turn.state = "complete";
          } else {
            turn.state = "error";
            const message =
              typeof caught === "object" && caught && "error" in caught
                ? String((caught as { error: unknown }).error)
                : "The copilot could not respond.";
            turn.content += `\n\n_${message}_`;
          }
        }
      });
    } finally {
      runInAction(() => {
        this.isStreaming = false;
        this.abortController = null;
      });
      // Persist the full transcript once the turn settles, whatever the
      // outcome, so a reload returns the user to where they were.
      this.persist(workspaceSlug);
    }
  };

  approve = async (workspaceSlug: string, actionId: string, argumentsOverride?: Record<string, unknown>) => {
    const pendingAction = this.findAction(actionId);
    if (!pendingAction || pendingAction.status !== "pending") return;

    // The card may have edited the proposal (e.g. the sub-items/separate choice
    // or item titles); those edits ride along as the final arguments.
    if (argumentsOverride) pendingAction.arguments = argumentsOverride;

    pendingAction.status = "approved";
    try {
      const result = await copilotService.executeAction(workspaceSlug, {
        tool: pendingAction.tool,
        arguments: pendingAction.arguments,
      });
      runInAction(() => {
        pendingAction.status = result.error ? "failed" : "approved";
        pendingAction.error = typeof result.error === "string" ? result.error : undefined;
      });
    } catch (caught) {
      runInAction(() => {
        pendingAction.status = "failed";
        const message =
          typeof caught === "object" && caught && "error" in caught
            ? String((caught as { error: unknown }).error)
            : "The request failed.";
        pendingAction.error = message;
      });
    }
  };

  reject = (actionId: string) => {
    const pendingAction = this.findAction(actionId);
    if (pendingAction && pendingAction.status === "pending") pendingAction.status = "rejected";
  };

  private persistable = (): TAICopilotMessage[] =>
    this.turns
      .filter((turn) => turn.state === "complete" && turn.content.trim().length > 0)
      .map((turn) => ({ role: turn.role, content: turn.content }));

  /**
   * Load the persisted conversation for a workspace. Switches the panel to
   * that workspace's history (the copilot is per-workspace).
   */
  loadSession = async (workspaceSlug: string) => {
    this.workspaceSlug = workspaceSlug;
    this.turns = [];
    this.isLoadingSession = true;
    try {
      const session = await copilotService.getCopilotSession(workspaceSlug);
      runInAction(() => {
        this.turns = session.messages.map((message, index) => ({
          id: `loaded-${index}-${message.role}`,
          role: message.role,
          content: message.content,
          state: "complete" as const,
          actions: [],
          toolResults: [] as TAICopilotToolResult[],
        }));
      });
    } catch {
      // A failed load must not block the chat; it just starts empty.
      runInAction(() => {
        this.turns = [];
      });
    } finally {
      runInAction(() => {
        this.isLoadingSession = false;
      });
    }
  };

  /** Persist the current transcript (fire-and-forget). */
  private persist = (workspaceSlug: string) => {
    const messages = this.persistable();
    void copilotService.saveCopilotSession(workspaceSlug, { messages }).catch(() => {
      // Persistence is best-effort; a failed save must not disturb the chat.
    });
  };

  newChat = async (workspaceSlug: string) => {
    this.abortController?.abort();
    await copilotService.clearCopilotSession(workspaceSlug).catch(() => {});
    runInAction(() => {
      this.turns = [];
      this.contextChips = [];
      this.isStreaming = false;
    });
  };
}
