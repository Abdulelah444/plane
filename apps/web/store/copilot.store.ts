/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { action, makeObservable, observable, runInAction } from "mobx";
// plane imports
import { AICopilotService } from "@plane/services";
import type {
  TAICopilotAction,
  TAICopilotCardStatus,
  TAICopilotDecisionOutcome,
  TAICopilotMessage,
  TAICopilotSessionMessage,
  TAICopilotSessionPayload,
  TAICopilotSessionSummary,
  TAICopilotToolResult,
} from "@plane/types";

const copilotService = new AICopilotService();

export type TCopilotMessageState = "complete" | "streaming" | "error";

/** The most-specific item a screen-context payload names, as a short label. */
export const copilotScreenLabel = (context?: Record<string, unknown>): string | undefined => {
  const screen = context?.screen;
  if (!Array.isArray(screen) || screen.length === 0) return undefined;
  const first = screen[0] as Record<string, unknown> | undefined;
  if (!first) return undefined;
  const summary = (first.summary ?? {}) as Record<string, unknown>;
  const identifier = summary.identifier;
  if (typeof identifier === "string" && identifier.length > 0) return identifier;
  const title = first.title;
  return typeof title === "string" && title.length > 0 ? title : undefined;
};

/** A visible line of activity: what the copilot is doing right now. */
export type TCopilotStep = {
  id: string;
  text: string;
};

export type TCopilotTurn = TAICopilotMessage & {
  id: string;
  state: TCopilotMessageState;
  /** The failure message for an errored turn; render-only, never sent upstream. */
  error?: string;
  /** The on-screen context label (e.g. "OWNIT-12") this turn was asked against,
   * render-only, used to draw a "Now on" divider when it changes. */
  contextLabel?: string;
  /** Write actions the model proposed during this assistant turn. */
  actions: (TAICopilotAction & {
    status: TAICopilotCardStatus;
    /** The user's note when the card was rejected, carried into the decision. */
    note?: string;
    /** The backend's error message when a write failed, shown verbatim. */
    error?: string;
    /** The executed result, kept so a resolved card can show what ran. */
    result?: Record<string, unknown>;
    /** True once the server reported this write executed, so a retry never runs it twice. */
    applied?: boolean;
  })[];
  /** Read-tool lookups the model made, shown for transparency. */
  toolResults: TAICopilotToolResult[];
  /** Compact activity lines shown while the turn works. */
  steps: TCopilotStep[];
};

/** How long a proposed card stays actionable before it expires. */
export const CARD_EXPIRY_MS = 24 * 60 * 60 * 1000;

export interface ICopilotStore {
  isOpen: boolean;
  isStreaming: boolean;
  /** True while an approval/rejection decision is being applied and continued. */
  isApplyingDecision: boolean;
  turns: TCopilotTurn[];
  abortController: AbortController | null;
  /** Which workspace the loaded/active conversation belongs to. */
  workspaceSlug: string | null;
  isLoadingSession: boolean;
  /** The active session's identity and optimistic-concurrency token. */
  sessionId: string | null;
  sessionVersion: number;
  /** The chat history list: past chats plus the active chat, newest first. */
  sessions: TAICopilotSessionSummary[];
  isLoadingHistory: boolean;
  /** A ready-made prompt injected by an "Ask copilot about this" entry point,
   * picked up by the panel and pre-filled into the input. */
  suggestedPrompt: string | undefined;

  toggle: (value?: boolean) => void;
  /** Open the panel and (optionally) pre-fill a suggested prompt. The entity the
   * copilot is looking at now comes from the screen-context registry, not here. */
  focus: (suggestedPrompt?: string) => void;
  reset: () => void;
  /** Abort the in-flight model turn, keeping whatever text arrived. */
  cancel: () => void;
  send: (workspaceSlug: string, content: string, context?: Record<string, unknown>) => Promise<void>;
  /** Re-run a failed assistant turn, replaying its user message or continuation. */
  retry: (workspaceSlug: string, turnId: string) => Promise<void>;
  approve: (workspaceSlug: string, actionId: string, argumentsOverride?: Record<string, unknown>) => Promise<void>;
  reject: (workspaceSlug: string, actionId: string, note?: string) => Promise<void>;
  /** Mark a proposed write as passed over, so the model hears "skipped". */
  skip: (workspaceSlug: string, actionId: string) => Promise<void>;
  /** Reset an expired card to pending with a fresh proposal timestamp. */
  repropose: (workspaceSlug: string, actionId: string) => Promise<void>;
  loadSession: (workspaceSlug: string) => Promise<void>;
  newChat: (workspaceSlug: string) => Promise<void>;
  /** Load the chat history list for the workspace. */
  listHistory: (workspaceSlug: string) => Promise<void>;
  /** Reopen a past chat: it becomes the active session (the current one is archived). */
  openSession: (workspaceSlug: string, sessionId: string) => Promise<void>;
}

export class CopilotStore implements ICopilotStore {
  isOpen = false;
  isStreaming = false;
  isApplyingDecision = false;
  turns: TCopilotTurn[] = [];
  abortController: AbortController | null = null;
  workspaceSlug: string | null = null;
  isLoadingSession = false;
  sessionId: string | null = null;
  sessionVersion = 0;
  sessions: TAICopilotSessionSummary[] = [];
  isLoadingHistory = false;
  suggestedPrompt: string | undefined = undefined;
  private expiryTimer: ReturnType<typeof setInterval> | null = null;
  /** The context of the last sent turn, replayed so a retry sees the same entity. */
  private lastContext: Record<string, unknown> | undefined = undefined;

  constructor() {
    makeObservable(this, {
      isOpen: observable,
      isStreaming: observable,
      isApplyingDecision: observable,
      turns: observable,
      abortController: observable.ref,
      workspaceSlug: observable,
      isLoadingSession: observable,
      sessionId: observable,
      sessionVersion: observable,
      sessions: observable,
      isLoadingHistory: observable,
      suggestedPrompt: observable.ref,
      toggle: action,
      focus: action,
      reset: action,
      cancel: action,
      send: action,
      retry: action,
      approve: action,
      reject: action,
      skip: action,
      repropose: action,
      loadSession: action,
      newChat: action,
      listHistory: action,
      openSession: action,
    });
    this.startExpiryTimer();
  }

  /**
   * A single interval flips overdue pending cards to ``expired``. It runs for
   * the store's lifetime (the store is a singleton) and only touches the loaded
   * workspace, so a card left open past its window expires without any user
   * interaction and the change is persisted.
   */
  private startExpiryTimer = () => {
    if (typeof window === "undefined" || this.expiryTimer) return;
    this.expiryTimer = setInterval(() => {
      if (this.workspaceSlug) this.expireOverdueCards(this.workspaceSlug);
    }, 30_000);
  };

  toggle = (value?: boolean) => {
    this.isOpen = value ?? !this.isOpen;
    // Closing the panel drops any lingering suggested prompt so a later open
    // does not resurrect an old "Ask about this" prompt.
    if (this.isOpen === false) {
      this.suggestedPrompt = undefined;
    }
  };

  /**
   * Open the panel and (optionally) pre-fill a suggested prompt. The prompt stays
   * until the panel closes (``toggle(false)``) or is reset, so the input keeps it
   * across an open/close cycle; a fresh ask always re-sets it. The entity the
   * user is looking at is carried by the screen-context registry instead.
   */
  focus = (suggestedPrompt?: string) => {
    this.suggestedPrompt = suggestedPrompt;
    this.isOpen = true;
  };

  reset = () => {
    this.abortController?.abort();
    this.abortController = null;
    this.turns = [];
    this.isStreaming = false;
    this.isApplyingDecision = false;
    this.sessionId = null;
    this.sessionVersion = 0;
    this.suggestedPrompt = undefined;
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

  private findTurn = (turnId: string) => this.turns.find((turn) => turn.id === turnId) ?? null;

  private history = (): TAICopilotMessage[] =>
    this.turns
      // A failed turn keeps its content so a follow-up or retry retains whatever
      // the model already said; only its error message (held on ``turn.error``)
      // is excluded, so a failure can never poison the conversation.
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

  /** Compact activity lines shown while a turn works; no blank chat. */
  private pushStep = (turn: TCopilotTurn, text: string) => {
    const step: TCopilotStep = { id: `step-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`, text };
    turn.steps = [...turn.steps, step].slice(-8);
  };

  private applyEventToNextTurn = (workspaceSlug: string, event: unknown, turnId: string) => {
    const turn = this.findTurn(turnId);
    if (!turn) return;
    const e = event as {
      type: string;
      text?: string;
      action?: TAICopilotAction;
      tool?: string;
      result?: Record<string, unknown>;
      id?: string;
      arguments?: Record<string, unknown>;
      message?: string;
      status?: "applied" | "failed";
      error?: string;
    };
    if (e.type === "text_delta" && e.text) {
      turn.content += e.text;
    } else if (e.type === "tool_call_proposed" && e.action) {
      turn.actions.push({ ...e.action, status: "waiting", proposed_at: new Date().toISOString() });
      this.pushStep(turn, "Proposing a change");
    } else if (e.type === "tool_result") {
      turn.toolResults.push({
        id: e.id ?? `${e.tool}-${Date.now()}`,
        tool: e.tool ?? "",
        result: e.result ?? {},
        arguments: e.arguments ?? {},
      });
      this.pushStep(turn, "Looking something up");
    } else if (e.type === "card_status" && e.id) {
      // The resume endpoint reports each executed write's real outcome before
      // the continuation, so a card that failed stops pretending it applied.
      const card = turn.actions.find((candidate) => candidate.id === e.id);
      if (card) {
        if (e.status === "applied") {
          card.status = "approved";
          card.result = e.result;
          card.error = undefined;
          card.applied = true;
        } else if (e.status === "failed") {
          card.status = "failed";
          card.error = e.error ?? "Could not apply. Check permissions or try again.";
          card.result = e.result;
          card.applied = false;
        }
      }
    } else if (e.type === "error" && e.message) {
      turn.state = "error";
      turn.error = e.message;
    } else if (e.type === "done") {
      turn.state = "complete";
    }
    // Persist the evolving transcript so a mid-turn reload keeps cards.
    if (turn.state !== "streaming" || e.type === "done" || e.type === "tool_call_proposed") {
      this.persist(workspaceSlug);
    }
  };

  send = async (workspaceSlug: string, content: string, context?: Record<string, unknown>) => {
    if (this.isStreaming || !content.trim()) return;

    const userTurn: TCopilotTurn = {
      id: `user-${Date.now()}`,
      role: "user",
      content: content.trim(),
      state: "complete",
      actions: [],
      toolResults: [],
      steps: [],
      contextLabel: copilotScreenLabel(context),
    };
    const history = [...this.history(), { role: "user" as const, content: content.trim() }];
    const read_memory = this.readMemory();

    const assistantTurn: TCopilotTurn = {
      id: `assistant-${Date.now()}`,
      role: "assistant",
      content: "",
      state: "streaming",
      actions: [],
      toolResults: [],
      steps: [],
    };

    this.turns = [...this.turns, userTurn, assistantTurn];
    this.pushStep(assistantTurn, "Thinking…");
    this.lastContext = context;

    await this.streamAssistantTurn(workspaceSlug, assistantTurn, history, read_memory, context);
  };

  /** A human-visible failure message from a thrown error, never sent upstream. */
  private errorMessage = (caught: unknown, fallback: string): string =>
    typeof caught === "object" && caught !== null && "error" in caught
      ? String((caught as { error: unknown }).error)
      : fallback;

  /** The nearest user turn before ``turnId``; its message is what a retry resends. */
  private precedingUserTurn = (turnId: string): TCopilotTurn | null => {
    const index = this.turns.findIndex((turn) => turn.id === turnId);
    for (let i = index - 1; i >= 0; i--) {
      if (this.turns[i].role === "user") return this.turns[i];
    }
    return null;
  };

  /**
   * Stream one assistant turn to completion, or mark it errored. Owns the abort
   * controller and the streaming flag, and persists the transcript on the way out.
   * Shared by ``send`` and ``retry`` so both treat a failed stream identically.
   */
  private streamAssistantTurn = async (
    workspaceSlug: string,
    turn: TCopilotTurn,
    messages: TAICopilotMessage[],
    read_memory: { tool: string; result: Record<string, unknown> }[],
    context?: Record<string, unknown>
  ) => {
    const controller = new AbortController();
    this.abortController = controller;
    this.isStreaming = true;

    try {
      await copilotService.streamCopilotTurn(
        workspaceSlug,
        { messages, context, read_memory },
        { signal: controller.signal, onEvent: (event) => this.applyEventToNextTurn(workspaceSlug, event, turn.id) }
      );
      runInAction(() => {
        const current = this.findTurn(turn.id);
        if (current && current.state === "streaming") current.state = "complete";
      });
    } catch (caught) {
      const aborted = caught instanceof DOMException && caught.name === "AbortError";
      runInAction(() => {
        const current = this.findTurn(turn.id);
        if (!current) return;
        if (aborted) {
          current.state = "complete";
        } else {
          current.state = "error";
          current.error = this.errorMessage(caught, "The copilot could not respond.");
        }
      });
    } finally {
      runInAction(() => {
        this.isStreaming = false;
        this.abortController = null;
      });
      this.persist(workspaceSlug);
    }
  };

  /**
   * Re-run a failed assistant turn. A failure during the initial send has only
   * waiting cards (or none) and is retried by replaying the user message into a
   * fresh stream; a failure during the post-decision continuation has settled
   * cards and is retried by re-running that continuation without re-executing
   * writes the server already applied.
   */
  retry = async (workspaceSlug: string, turnId: string) => {
    if (this.isStreaming || this.isApplyingDecision) return;
    const turn = this.findTurn(turnId);
    if (!turn || turn.role !== "assistant" || turn.state !== "error") return;

    const settled = turn.actions.filter((a) => a.status !== "waiting" && a.status !== "pending");
    if (settled.length > 0) {
      runInAction(() => {
        turn.state = "streaming";
        turn.error = undefined;
      });
      await this.resumeAfterDecision(workspaceSlug, turn, true);
      return;
    }

    const userTurn = this.precedingUserTurn(turnId);
    if (!userTurn) return;

    runInAction(() => {
      turn.state = "streaming";
      turn.error = undefined;
      turn.content = "";
      turn.actions = [];
      turn.toolResults = [];
      turn.steps = [];
    });
    this.pushStep(turn, "Thinking…");

    const history = this.history();
    const read_memory = this.readMemory();
    await this.streamAssistantTurn(workspaceSlug, turn, history, read_memory, this.lastContext);
  };

  private refreshPages = (workspaceSlug: string) => {
    if (typeof window === "undefined") return;
    window.dispatchEvent(new CustomEvent("plane:copilot-refresh", { detail: { workspaceSlug } }));
  };

  /**
   * Run the model continuation after all of a turn's cards are settled. Builds
   * the turn payload the server needs to reconstruct the tool-call history and,
   * crucially, a single ``decision.outcomes`` list describing every card's
   * ruling — approved, rejected or skipped — so the server executes only what
   * the user approved. Guarded so a batch approval (several cards settled in
   * quick succession) triggers exactly one continuation and one resume request.
   */
  private resumeAfterDecision = async (workspaceSlug: string, turn: TCopilotTurn, retrying = false) => {
    if (this.isApplyingDecision) return; // One continuation at a time across the panel.
    this.isApplyingDecision = true;
    this.pushStep(turn, "Applying your decision…");

    const history = this.history();
    const read_memory = this.readMemory();

    const outcomes: TAICopilotDecisionOutcome[] = turn.actions.map((a) => {
      if (a.status === "approved") {
        // On a retry, a write the server already applied must not execute twice.
        if (retrying && a.applied) return { id: a.id, skipped: true };
        return { id: a.id, approved: true, arguments: a.arguments };
      }
      if (a.status === "rejected") return { id: a.id, rejected: true, note: a.note };
      if (a.status === "expired") return { id: a.id, expired: true };
      return { id: a.id, skipped: true };
    });

    const controller = new AbortController();
    this.abortController = controller;
    this.isStreaming = true;

    try {
      await copilotService.resumeCopilotTurn(
        workspaceSlug,
        {
          messages: history,
          read_memory,
          turn: {
            id: turn.id,
            content: turn.content,
            actions: turn.actions.map((a) => ({
              id: a.id,
              tool: a.tool,
              arguments: a.arguments,
              description: a.description,
            })),
            tool_results: turn.toolResults.map((t) => ({
              id: t.id,
              tool: t.tool,
              arguments: t.arguments,
              result: t.result,
            })),
          },
          decision: { outcomes },
        },
        {
          signal: controller.signal,
          onEvent: (event) => this.applyEventToNextTurn(workspaceSlug, event, turn.id),
        }
      );
      runInAction(() => {
        const current = this.findTurn(turn.id);
        if (current && current.state === "streaming") current.state = "complete";
      });
    } catch (caught) {
      const aborted = caught instanceof DOMException && caught.name === "AbortError";
      runInAction(() => {
        const current = this.findTurn(turn.id);
        if (current && !aborted) {
          current.state = "error";
          current.error = this.errorMessage(caught, "The copilot could not continue.");
        }
      });
    } finally {
      runInAction(() => {
        this.isApplyingDecision = false;
        this.isStreaming = false;
        this.abortController = null;
      });
      this.persist(workspaceSlug);
      this.refreshPages(workspaceSlug);
    }
  };

  /** One turn is settled once every card in it has a terminal status. */
  private trySettleTurn = (workspaceSlug: string, turn: TCopilotTurn) => {
    const stillPending = turn.actions.some((a) => a.status === "waiting" || a.status === "pending");
    // A multi-step request may keep a card waiting (the user's next decision);
    // only continue once nothing is left to answer for this turn.
    if (stillPending || this.isApplyingDecision) return;
    void this.resumeAfterDecision(workspaceSlug, turn);
  };

  approve = async (workspaceSlug: string, actionId: string, argumentsOverride?: Record<string, unknown>) => {
    const pendingAction = this.findAction(actionId);
    if (!pendingAction || (pendingAction.status !== "waiting" && pendingAction.status !== "pending")) return;

    const turn = this.turns.find((t) => t.actions.some((a) => a.id === actionId));
    if (!turn) return;

    // The card may have edited the proposal (e.g. the sub-items/separate choice
    // or item titles); those edits ride along as the final arguments.
    if (argumentsOverride) pendingAction.arguments = argumentsOverride;

    pendingAction.status = "approved";
    this.persist(workspaceSlug);

    // The outcome rides along in the single resume request; nothing executes
    // until the whole turn is settled and the server runs the approved subset.
    this.trySettleTurn(workspaceSlug, turn);
  };

  reject = async (workspaceSlug: string, actionId: string, note?: string) => {
    const pendingAction = this.findAction(actionId);
    if (!pendingAction || (pendingAction.status !== "waiting" && pendingAction.status !== "pending")) return;

    const turn = this.turns.find((t) => t.actions.some((a) => a.id === actionId));
    if (!turn) return;

    pendingAction.status = "rejected";
    pendingAction.note = note;
    this.persist(workspaceSlug);

    // Rejection needs no execution; the note travels in this card's outcome so
    // the model can adjust or stop. It never retries the identical action unasked.
    this.trySettleTurn(workspaceSlug, turn);
  };

  skip = async (workspaceSlug: string, actionId: string) => {
    const pendingAction = this.findAction(actionId);
    if (!pendingAction || (pendingAction.status !== "waiting" && pendingAction.status !== "pending")) return;

    const turn = this.turns.find((t) => t.actions.some((a) => a.id === actionId));
    if (!turn) return;

    pendingAction.status = "skipped";
    this.persist(workspaceSlug);

    this.trySettleTurn(workspaceSlug, turn);
  };

  repropose = async (workspaceSlug: string, actionId: string) => {
    const expiredAction = this.findAction(actionId);
    if (!expiredAction || expiredAction.status !== "expired") return;

    // The intent did not expire, only the data did: put the card back in front
    // of the user with a fresh proposal timestamp and a clean slate.
    expiredAction.status = "waiting";
    expiredAction.proposed_at = new Date().toISOString();
    expiredAction.error = undefined;
    expiredAction.result = undefined;
    this.persist(workspaceSlug);
  };

  /**
   * Flip any pending card whose proposal timestamp is past the expiry window to
   * ``expired``. Runs on a timer and on session load, so a card that outlived
   * its window while the panel was closed is expired the moment it is seen.
   */
  private expireOverdueCards = (workspaceSlug: string) => {
    const now = Date.now();
    let changed = false;
    runInAction(() => {
      for (const turn of this.turns) {
        for (const card of turn.actions) {
          if (card.status !== "waiting" && card.status !== "pending") continue;
          if (!card.proposed_at) continue;
          const proposedAt = Date.parse(card.proposed_at);
          if (Number.isNaN(proposedAt) || now - proposedAt < CARD_EXPIRY_MS) continue;
          card.status = "expired";
          changed = true;
        }
      }
    });
    if (changed) this.persist(workspaceSlug);
  };

  private persistable = (): (TAICopilotMessage & { error?: string; cards?: unknown[]; tool_results?: unknown[] })[] =>
    this.turns.map((turn) => ({
      role: turn.role,
      content: turn.content,
      error: turn.error,
      cards: turn.actions.map((a) => ({
        id: a.id,
        tool: a.tool,
        arguments: a.arguments,
        description: a.description,
        status: a.status,
        proposed_at: a.proposed_at,
        error: a.error,
        result: a.result,
        applied: a.applied,
      })),
      tool_results: turn.toolResults.map((t) => ({
        id: t.id,
        tool: t.tool,
        arguments: t.arguments,
        result: t.result,
      })),
    }));

  /**
   * Replace the visible turns and active-session identity from a server payload.
   * Shared by ``loadSession``, ``newChat`` and ``openSession`` so the message →
   * turn mapping lives in one place.
   */
  private applySessionPayload = (session: TAICopilotSessionPayload) => {
    this.sessionId = session.session_id;
    this.sessionVersion = session.version;
    this.turns = session.messages.map((message, index) => ({
      id: `loaded-${index}-${message.role}`,
      role: message.role,
      content: message.content,
      // A persisted failure reloads as an errored turn so its Retry action
      // is still available instead of silently vanishing.
      state: (message.error ? "error" : "complete") as TCopilotMessageState,
      error: typeof message.error === "string" ? message.error : undefined,
      actions: (message.cards ?? []).map((card) => {
        const c = card as Record<string, unknown>;
        return {
          id: String(c.id ?? ""),
          tool: String(c.tool ?? ""),
          arguments: (c.arguments as Record<string, unknown>) ?? {},
          description: String(c.description ?? ""),
          status: (c.status as TAICopilotCardStatus) ?? "waiting",
          proposed_at: typeof c.proposed_at === "string" ? c.proposed_at : undefined,
          error: typeof c.error === "string" ? c.error : undefined,
          result: c.result as Record<string, unknown> | undefined,
          applied: c.applied === true,
        };
      }),
      toolResults: (message.tool_results ?? []).map((entry: unknown) => {
        const r = entry as Record<string, unknown>;
        return {
          id: String(r.id ?? ""),
          tool: String(r.tool ?? ""),
          result: (r.result as Record<string, unknown>) ?? {},
          arguments: (r.arguments as Record<string, unknown>) ?? {},
        };
      }),
      steps: [],
    }));
  };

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
      runInAction(() => this.applySessionPayload(session));
    } catch {
      // A failed load must not block the chat; it just starts empty.
      runInAction(() => {
        this.sessionId = null;
        this.sessionVersion = 0;
        this.turns = [];
      });
    } finally {
      runInAction(() => {
        this.isLoadingSession = false;
      });
      // A card that expired while the panel was closed flips the moment it is
      // loaded, so Approve/Reject are already disabled on first render.
      this.expireOverdueCards(workspaceSlug);
    }
  };

  /**
   * Persist the current transcript (fire-and-forget), serialized through one
   * promise queue. Snapshotting the payload now and enqueueing it means two
   * rapid saves write in the order they were requested instead of overlapping,
   * so a slower earlier PUT cannot land after a later one and clobber it.
   * Each queued save also carries the optimistic-concurrency version *current
   * when it runs*, so consecutive saves in one queue never trip over each other.
   */
  private persistQueue: Promise<unknown> = Promise.resolve();
  private persist = (workspaceSlug: string) => {
    const messages = this.persistable()
      .filter((m) => m.content.trim().length > 0 || (m.cards?.length ?? 0) > 0 || Boolean(m.error))
      .map(({ role, content, error, cards, tool_results }) => ({ role, content, error, cards, tool_results }));
    // Deep-copy the snapshot so a queued save writes exactly what was current
    // when it was requested, not whatever the card objects point to later.
    const snapshot = JSON.parse(JSON.stringify(messages)) as TAICopilotSessionMessage[];
    this.persistQueue = this.persistQueue.then(() => this.saveSnapshot(workspaceSlug, snapshot)).catch(() => {});
  };

  /** One queued snapshot save, carrying the version current when it runs. */
  private saveSnapshot = async (workspaceSlug: string, snapshot: TAICopilotSessionMessage[]) => {
    const version = this.sessionVersion;
    try {
      const saved = await copilotService.saveCopilotSession(workspaceSlug, { messages: snapshot, version });
      runInAction(() => {
        this.sessionId = saved.session_id;
        this.sessionVersion = saved.version;
      });
    } catch (error) {
      // A stale save means another tab advanced this session; adopt its state.
      if ((error as { code?: unknown }).code === "version_conflict") this.reconcile(workspaceSlug);
    }
  };

  /**
   * A stale save means another tab advanced this session. Adopt the server's
   * version. Skipped while a turn is in flight so a reload never clobbers a
   * streaming bubble; the settle-time save reconciles instead.
   */
  private reconcile = (workspaceSlug: string) => {
    if (this.isStreaming || this.isApplyingDecision) return;
    void this.loadSession(workspaceSlug);
  };

  newChat = async (workspaceSlug: string) => {
    this.abortController?.abort();
    try {
      // Start a fresh chat: the server archives the active one non-destructively.
      const session = await copilotService.createCopilotSession(workspaceSlug);
      runInAction(() => {
        this.applySessionPayload(session);
        this.isStreaming = false;
        this.isApplyingDecision = false;
      });
    } catch {
      // Even if starting fails, the input clears; the next save lazily creates
      // an active session.
      runInAction(() => {
        this.sessionId = null;
        this.sessionVersion = 0;
        this.turns = [];
        this.isStreaming = false;
        this.isApplyingDecision = false;
      });
    }
  };

  /** Load the workspace's chat history list (past chats plus the active chat). */
  listHistory = async (workspaceSlug: string) => {
    this.isLoadingHistory = true;
    try {
      const sessions = await copilotService.getCopilotSessions(workspaceSlug);
      runInAction(() => {
        this.sessions = sessions;
      });
    } catch {
      runInAction(() => {
        this.sessions = [];
      });
    } finally {
      runInAction(() => {
        this.isLoadingHistory = false;
      });
    }
  };

  /** Reopen a past chat: it becomes the active session (the current one is archived). */
  openSession = async (workspaceSlug: string, sessionId: string) => {
    this.abortController?.abort();
    try {
      const session = await copilotService.setCopilotSessionArchived(workspaceSlug, sessionId, false);
      runInAction(() => {
        this.applySessionPayload(session);
        this.isStreaming = false;
        this.isApplyingDecision = false;
      });
      // The previous active chat just moved into history.
      await this.listHistory(workspaceSlug);
    } catch {
      // A failed switch leaves the current chat untouched.
    }
  };
}
