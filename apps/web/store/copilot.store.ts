/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { action, computed, makeObservable, observable, runInAction } from "mobx";
// plane imports
import { setToast } from "@plane/blocks/toast";
import { AICopilotService } from "@plane/services";
import type {
  TAICopilotAction,
  TAICopilotCardStatus,
  TAICopilotDecision,
  TAICopilotDecisionOutcome,
  TAICopilotMessage,
  TAICopilotMessageFeedback,
  TAICopilotSessionMessage,
  TAICopilotSessionPayload,
  TAICopilotSessionSummary,
  TAICopilotToolResult,
  TAICopilotStreamEvent,
  TCopilotAttachment,
  TCopilotDockSide,
  TCopilotDocument,
  TCopilotSessionAttachment,
  TCopilotVisual,
  TCopilotVisualFence,
  TCopilotWindowMode,
  TUserCopilotSettingsUpdate as TCopilotUserCopilotSettingsUpdate,
} from "@plane/types";
import type { IPlaceIssueStore } from "@plane/editor";
import { copilotFollowUps, type TCopilotSuggestionInput } from "@/components/copilot/copilot-follow-ups";
import {
  insertVisualArguments,
  visualFences,
  visualFromFence,
  visualPageName,
  type TPlaceOutcome,
  type TPlaceVisualArgs,
} from "@/components/copilot/copilot-visual-place";
import { clientStep, lookupLabel } from "@/store/copilot-tool-labels";
import { placeStore, visualKey } from "@/store/place.store";

const copilotService = new AICopilotService();

/** The docked panel's default and bounds (px). Persisted locally per device. */
export const DOCKED_DEFAULT_WIDTH = 420;
export const DOCKED_MIN_WIDTH = 280;
export const DOCKED_MAX_WIDTH = 720;
const DOCKED_WIDTH_KEY = "plane:copilot:docked-width";
/** Keeps timeline part ids unique when two land in the same millisecond. */
let partCounter = 0;
/** Per-workspace store of the last turn's context, so a Retry after a reload
 * replays into the same screen context instead of an empty one. */
const CONTEXT_KEY = (workspaceSlug: string) => `plane:copilot:context:${workspaceSlug}`;

/** Read the last persisted context for a workspace, tolerating any stored shape. */
function readContext(workspaceSlug: string): Record<string, unknown> | undefined {
  if (typeof window === "undefined") return undefined;
  try {
    const raw = window.localStorage.getItem(CONTEXT_KEY(workspaceSlug));
    if (!raw) return undefined;
    const parsed = JSON.parse(raw) as unknown;
    return parsed && typeof parsed === "object" ? (parsed as Record<string, unknown>) : undefined;
  } catch {
    return undefined;
  }
}

/** Persist the last context, dropping it on a serialization or quota failure. */
function writeContext(workspaceSlug: string, context: Record<string, unknown> | undefined): void {
  if (typeof window === "undefined") return;
  try {
    if (context === undefined) window.localStorage.removeItem(CONTEXT_KEY(workspaceSlug));
    else window.localStorage.setItem(CONTEXT_KEY(workspaceSlug), JSON.stringify(context));
  } catch {
    // Ignore quota/private-mode failures; the retry simply starts empty.
  }
}

/** Read the docked width from localStorage, tolerating anything stored there. */
function readDockedWidth(): number {
  if (typeof window === "undefined") return DOCKED_DEFAULT_WIDTH;
  try {
    const raw = window.localStorage.getItem(DOCKED_WIDTH_KEY);
    if (!raw) return DOCKED_DEFAULT_WIDTH;
    const value = Number(raw);
    if (!Number.isFinite(value)) return DOCKED_DEFAULT_WIDTH;
    return Math.min(Math.max(value, DOCKED_MIN_WIDTH), DOCKED_MAX_WIDTH);
  } catch {
    return DOCKED_DEFAULT_WIDTH;
  }
}

export type TCopilotMessageState = "complete" | "streaming" | "error" | "stopped";

/**
 * A copilot surface that can be switched off per workspace (by an admin) and
 * per person. Everything defaults ON. ``richResults`` is the app-native answer
 * (work-item cards with live state/assignee/priority, charts); ``sources`` is the
 * always-visible list of entities an answer used; ``insertIntoPage`` is the
 * "Insert into page" / "Save as page" actions. ``inlineEntries`` is the set of
 * "one click away" entry points (Ask-copilot headers, row menus, the Power-K
 * command, comment actions, create-form suggestions and the launcher).
 */
export type TCopilotInlineSurface =
  | "richResults"
  | "sources"
  | "insertIntoPage"
  | "inlineEntries"
  | "comments"
  | "createForm"
  | "intake"
  | "chatSlash";

/** The effective on/off state of every inline surface, keyed by surface. */
export type TCopilotSurfaceState = Record<TCopilotInlineSurface, boolean>;

/** The temporary settings-model fields card 52 replaces (read from the settings API today).
 *
 * Optional and loosely typed on purpose: the effective read accepts both the
 * full settings response and the update payload, without either type needing an
 * index signature.
 */
export type TCopilotSurfaceSettings = {
  /** Workspace admins may switch a surface off for the whole workspace. */
  rich_results_workspace_enabled?: boolean;
  rich_results_enabled?: boolean;
  sources_workspace_enabled?: boolean;
  sources_enabled?: boolean;
  insert_into_page_workspace_enabled?: boolean;
  insert_into_page_enabled?: boolean;
  inline_entries_workspace_enabled?: boolean;
  inline_entries_enabled?: boolean;
  comments_workspace_enabled?: boolean;
  comments_enabled?: boolean;
  create_form_workspace_enabled?: boolean;
  create_form_enabled?: boolean;
  intake_workspace_enabled?: boolean;
  intake_enabled?: boolean;
  chat_slash_workspace_enabled?: boolean;
  chat_slash_enabled?: boolean;
};

/**
 * A settings payload as the surface readers accept it. It is the settings API's
 * own type (whose surface fields are all optional), so both the full response
 * and a single-field save payload read the same way.
 */
type TSurfaceReadable = TCopilotSurfaceSettings;

/** Read the effective surface switches from the settings API payload.
 *
 * A surface is on only when the workspace admin allows it *and* the person has
 * not turned it off; a missing field means never set, so it defaults ON (the
 * default for new users). Card 52 folds these keys into the unified settings
 * model; the effective read then stays the same.
 */
export function readSurfaceState(settings?: TSurfaceReadable | null): TCopilotSurfaceState {
  return {
    richResults: settings?.rich_results_workspace_enabled !== false && settings?.rich_results_enabled !== false,
    sources: settings?.sources_workspace_enabled !== false && settings?.sources_enabled !== false,
    insertIntoPage:
      settings?.insert_into_page_workspace_enabled !== false && settings?.insert_into_page_enabled !== false,
    inlineEntries: settings?.inline_entries_workspace_enabled !== false && settings?.inline_entries_enabled !== false,
    comments: settings?.comments_workspace_enabled !== false && settings?.comments_enabled !== false,
    createForm: settings?.create_form_workspace_enabled !== false && settings?.create_form_enabled !== false,
    intake: settings?.intake_workspace_enabled !== false && settings?.intake_enabled !== false,
    chatSlash: settings?.chat_slash_workspace_enabled !== false && settings?.chat_slash_enabled !== false,
  };
}

/** Read the person's own switches from the settings payload (missing means on). */
export function readPersonalSurfaceState(settings?: TSurfaceReadable | null): Record<TCopilotInlineSurface, boolean> {
  return {
    richResults: settings?.rich_results_enabled !== false,
    sources: settings?.sources_enabled !== false,
    insertIntoPage: settings?.insert_into_page_enabled !== false,
    inlineEntries: settings?.inline_entries_enabled !== false,
    comments: settings?.comments_enabled !== false,
    createForm: settings?.create_form_enabled !== false,
    intake: settings?.intake_enabled !== false,
    chatSlash: settings?.chat_slash_enabled !== false,
  };
}

/** The settings-API keys a person's own switch writes, per surface. */
/**
 * The order the history list is shown in, mirroring the server's: pinned chats
 * first, then the chat whose last message is newest.
 */
export function sortSessions(sessions: TAICopilotSessionSummary[]): TAICopilotSessionSummary[] {
  // oxlint-disable-next-line no-array-sort -- sorts a copy, never the source array.
  return [...sessions].sort((a, b) => {
    if (a.is_pinned !== b.is_pinned) return a.is_pinned ? -1 : 1;
    return new Date(b.updated_at).getTime() - new Date(a.updated_at).getTime();
  });
}

const SURFACE_SETTING_KEY: Record<TCopilotInlineSurface, string> = {
  richResults: "rich_results_enabled",
  sources: "sources_enabled",
  insertIntoPage: "insert_into_page_enabled",
  inlineEntries: "inline_entries_enabled",
  comments: "comments_enabled",
  createForm: "create_form_enabled",
  intake: "intake_enabled",
  chatSlash: "chat_slash_enabled",
};

/** The settings-API keys the workspace-admin switch writes, per surface. */
const SURFACE_WORKSPACE_SETTING_KEY: Record<TCopilotInlineSurface, string> = {
  richResults: "rich_results_workspace_enabled",
  sources: "sources_workspace_enabled",
  insertIntoPage: "insert_into_page_workspace_enabled",
  inlineEntries: "inline_entries_workspace_enabled",
  comments: "comments_workspace_enabled",
  createForm: "create_form_workspace_enabled",
  intake: "intake_workspace_enabled",
  chatSlash: "chat_slash_workspace_enabled",
};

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

/**
 * One entry of a turn's thinking timeline, as the panel renders it: a `thought`
 * (the model's own working, streaming in) or a `step` (a tool line). The answer
 * is rendered after the parts that preceded it.
 *
 * `seconds` on a thought is how long that thought ran, filled in when it ends,
 * so a finished one reads "Thought for 12s".
 */
export type TCopilotTurnPart = {
  id: string;
  kind: "thought" | "step";
  text: string;
  /** The turn's sequence number: the panel renders by this, never regrouping. */
  seq?: string;
  /** A plumbing step (loading tools): hidden from the timeline, shown in debug. */
  internal?: boolean;
  seconds?: number;
  /** A step standing in for a call until the server sends its own line. */
  placeholder?: boolean;
  /** The tool call this step names, so its result attaches to this line. */
  callId?: string;
  /** The tool that ran: set so the panel can hide an internal one. */
  tool?: string;
  /** A stored document this step read, and the section it highlighted. */
  documentId?: string;
  section?: string;
  /** What that call was asked to do, and what it returned — shown on click. */
  arguments?: Record<string, unknown>;
  result?: Record<string, unknown>;
};

/** How a turn's live "Thinking" block is shown, per person. */
export type TReasoningDisplay = "collapsed" | "expanded" | "hidden";

/**
 * Per-proposal edit-form UI state, keyed by proposal id, so a batch re-render
 * (or a single pending card growing into a batch) never drops a card's open
 * form or the values the user already typed into it.
 */
export type TCopilotEditFormState = {
  /** Whether the card's edit form is open in the batch. */
  expanded: boolean;
  /** The draft field values, in each form's own shape. */
  draft: Record<string, unknown>;
};

export type TCopilotTurn = TAICopilotMessage & {
  id: string;
  state: TCopilotMessageState;
  /** The failure message for an errored turn; render-only, never sent upstream. */
  error?: string;
  /** The on-screen context label (e.g. "OWNIT-12") this turn was asked against,
   * render-only, used to draw a "Now on" divider when it changes. */
  contextLabel?: string;
  /** The model this assistant turn ran on, as the server recorded it. The panel
   * draws a "Switched to <model>" divider where it changes between turns. */
  model?: string;
  /** The provider id this assistant turn ran on (the chat's model override). */
  providerId?: string;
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
    /** True when the server says this change can be undone (has a stored inverse). */
    undoable?: boolean;
    /** True when the change has been undone (the card offers Redo instead). */
    undone?: boolean;
  })[];
  /** Read-tool lookups the model made, shown for transparency. */
  toolResults: TAICopilotToolResult[];
  /** The grouped plan this turn proposed, when the job was reviewed as one card. */
  planId?: string;
  /** Compact activity lines shown while the turn works. */
  steps: TCopilotStep[];
  /**
   * Thought, steps, answer — in the order they happened. The panel renders this
   * one timeline instead of separate panes, so a thought that leads into a group
   * of steps sits right above them.
   */
  parts?: TCopilotTurnPart[];
  /** True when the step budget ran out before the turn finished; the panel
   * offers a Continue button to let the model keep going. */
  budgetExhausted?: boolean;
  /** True when the user stopped the turn before it finished. */
  stopped?: boolean;
  /** When the turn started streaming, for the elapsed-time "Thinking…" line. */
  startedAt?: number;
  /** The server-stamped end time (epoch ms), so a reload shows the real duration. */
  finishedAt?: number;
  /** The server's own turn duration in seconds (0 while still streaming). */
  durationSeconds?: number;
  /** The applied event ids, so a resume-after-drop never replays a duplicate. */
  seenSeqs?: Set<string>;
  /** The W3C trace id of the turn's trace (empty when tracing is off), kept so
   * the transcript can link back to Langfuse. */
  traceId?: string;
  /** The user's thumbs rating on this assistant message, restored on reload. */
  feedback?: TAICopilotMessageFeedback;
  /** The 2–3 one-tap follow-up prompts offered under a settled answer. */
  followUps?: string[];
  /** The fenced visuals this answer shows, as the server recorded them on load. */
  visuals?: TCopilotVisualFence[];
};

/** How long a proposed card stays actionable before it expires. */
export const CARD_EXPIRY_MS = 24 * 60 * 60 * 1000;

/** How many of the conversation's visuals go back with each turn. Matches the
 * server's own cap (``MAX_IMPORTED_VISUALS``). */
export const MAX_HISTORY_VISUALS = 8;

/** The screen-context layers of a turn, most specific first (empty when none). */
const screenLayers = (context: Record<string, unknown> | undefined): { type?: string; id?: string }[] => {
  const screen = context?.screen;
  return Array.isArray(screen) ? (screen as { type?: string; id?: string }[]) : [];
};

/** A turn id unique within this page load. Two turns sent in the same
 * millisecond (a fast Regenerate or Resend) must still have distinct ids, or
 * the transcript cannot tell them apart. */
let turnSequence = 0;
const nextTurnId = (role: "user" | "assistant") => {
  turnSequence += 1;
  return `${role}-${Date.now()}-${turnSequence}`;
};

/**
 * The store's default English copy for the follow-up chips. The panel registers
 * the live ``t`` (``setTranslator``) so chips follow the user's language; tests
 * and any code path that settles a turn before the panel mounts still get
 * readable labels instead of raw keys.
 */
const DEFAULT_FOLLOW_UP_COPY: Record<string, (params?: Record<string, unknown>) => string> = {
  "copilot.follow_ups.did_everything_apply": () => "Did every change apply, and what is left?",
  "copilot.follow_ups.undo_or_change": () => "Undo that change or adjust it",
  "copilot.follow_ups.dig_into_items": () => "Show the key details of what you found",
  "copilot.follow_ups.narrow_the_search": () => "Narrow that down by priority",
  "copilot.follow_ups.answer_the_question": () => "Answer your question: yes, go ahead",
  "copilot.follow_ups.act_on_this": (params) => `What should we do next on ${String(params?.name ?? "this")}?`,
  "copilot.follow_ups.what_next": (params) => `What is the next step on ${String(params?.name ?? "this")}?`,
  "copilot.follow_ups.turn_into_items": () => "Turn that into work items",
  "copilot.follow_ups.shorten_the_answer": () => "Make that shorter",
};

/** A step standing in for a tool call until the server sends its own line. */
const isPlaceholderStep = (part: TCopilotTurnPart) => part.kind === "step" && Boolean(part.placeholder);

/** A loaded message's stored thinking, as the panel's timeline parts. */
function thinkingParts(message: unknown): TCopilotTurnPart[] {
  const stored = (message as { thinking?: unknown })?.thinking;
  if (!Array.isArray(stored)) return [];
  return (
    stored
      .filter(
        (
          entry
        ): entry is { kind?: string; text?: string; seconds?: number; internal?: boolean } & Record<string, unknown> =>
          Boolean(entry)
      )
      // Plumbing is kept (with ``internal``) so the admin debug view can list it,
      // but the visible timeline omits it in ``timelineBlocks``.
      .filter((entry) => (entry.kind === "thought" || entry.kind === "step") && Boolean(entry.text))
      .map((entry, index) => ({
        id: `loaded-part-${index}`,
        kind: entry.kind as "thought" | "step",
        text: String(entry.text),
        // The sequence number is stored so a reload renders the same order.
        seq: typeof entry.seq === "string" ? entry.seq : undefined,
        seconds: typeof entry.seconds === "number" ? entry.seconds : undefined,
        internal: entry.internal === true,
        // A step the server kept with its call and result opens after a reload too.
        callId: typeof entry.call_id === "string" ? entry.call_id : undefined,
        tool: typeof entry.tool === "string" ? entry.tool : undefined,
        arguments: (entry.arguments as Record<string, unknown> | undefined) ?? undefined,
        result: (entry.result as Record<string, unknown> | undefined) ?? undefined,
      }))
      // A stored timeline is trusted to be in order, but sort by seq so a message
      // written by an older worker (or by hand) still renders correctly.
      // oxlint-disable-next-line unicorn/no-array-sort -- a fresh array; toSorted needs es2023
      .sort((a, b) => (a.seq ?? "\uffff").localeCompare(b.seq ?? "\uffff"))
  );
}

function defaultTranslator(key: string, params?: Record<string, unknown>): string {
  const format = DEFAULT_FOLLOW_UP_COPY[key];
  return format ? format(params) : key;
}

export interface ICopilotStore {
  isOpen: boolean;
  isStreaming: boolean;
  /** True while an approval/rejection decision is being applied and continued. */
  isApplyingDecision: boolean;
  turns: TCopilotTurn[];
  /** Bumped on every streamed delta, so the panel re-paints per token. */
  streamTick: number;
  abortController: AbortController | null;
  /** Which workspace the loaded/active conversation belongs to. */
  workspaceSlug: string | null;
  isLoadingSession: boolean;
  /** Set when loading the active session failed; the panel shows it instead of
   * silently presenting an empty chat. */
  sessionLoadError: string | null;
  /** Set when loading the chat history list failed. */
  historyLoadError: string | null;
  /** The active session's identity and optimistic-concurrency token. */
  sessionId: string | null;
  sessionVersion: number;
  /** The conversation's chat attachments, restored from the session on load. */
  sessionAttachments: TCopilotSessionAttachment[];
  /** The conversation's stored documents, restored from the session on load. */
  sessionDocuments: TCopilotDocument[];
  /** How many earliest messages the server folded into the running summary. */
  summaryMessageCount: number;
  /** The chat history list: past chats plus the active chat, newest first. */
  sessions: TAICopilotSessionSummary[];
  isLoadingHistory: boolean;
  /** True while the next history page is loading (infinite scroll). */
  isLoadingMoreHistory: boolean;
  /** How many chats match the current search, across every loaded page. */
  historyTotal: number;
  /** True when another page of history follows the loaded ones. */
  historyHasMore: boolean;
  /** The history search term (name or anything said in a chat). */
  historySearch: string;
  /** A ready-made prompt injected by an "Ask copilot about this" entry point,
   * picked up by the panel and pre-filled into the input. */
  suggestedPrompt: string | undefined;
  /** floating | docked. Server-backed (per user), not device-local. */
  mode: TCopilotWindowMode;
  /** left | right, for the docked mode. Server-backed. */
  dockSide: TCopilotDockSide;
  /** Whether approval cards show before/after diffs by default. Server-backed. */
  alwaysShowDiffs: boolean;
  /** How a turn's thinking block is shown: collapsed (default), expanded, hidden. */
  reasoningDisplay: TReasoningDisplay;
  /** Whether the selection dropdown offers inferred suggestions (server-backed, on by default). */
  selectionSuggestionsEnabled: boolean;
  /** Set whether the selection dropdown offers inferred suggestions (optimistic). */
  setSelectionSuggestionsEnabled: (value: boolean) => Promise<void>;
  /** The effective on/off state of every inline surface (workspace allows AND
   * the person has not turned it off). Server-backed, on by default. */
  surfaces: TCopilotSurfaceState;
  /** The person's own switches as stored, so the admin view shows what it changes. */
  surfaceOverrides: Record<TCopilotInlineSurface, boolean>;
  /** True while the panel is collapsed to the launcher (conversation kept). */
  minimised: boolean;
  /** True while the user's window-mode preference is still loading. */
  isLoadingWindowSettings: boolean;
  /** A pending approval card is waiting, a turn finished while minimised, or
   * this person has open agent suggestions in the inbox (the launcher badge). */
  needsAttention: boolean;
  /** How many agent suggestions are open for this person (the inbox badge). */
  pendingSuggestionCount: number;
  /** Refresh the badge from the server; safe to call whenever the panel opens. */
  loadSuggestionCount: (workspaceSlug: string) => Promise<void>;
  /** Set the badge from a count the inbox already fetched (no extra request). */
  setSuggestionCount: (count: number) => void;
  /** The docked panel's width in px. Device-local, persisted to localStorage. */
  dockedWidth: number;
  /** True when the panel should focus its input on the next open (set by
   * ``focus``, not by a launcher/plain toggle, so opening never steals focus
   * from an editor the user is typing in). */
  focusInputOnOpen: boolean;
  /** Per-proposal edit-form UI state (open/closed + draft values), by proposal id. */
  editForms: Record<string, TCopilotEditFormState>;
  /** The provider id the user picked for this conversation in the model picker.
   * ``null`` means "use the default". Sent with every turn so the next message
   * runs on the chosen model without restarting the chat. */
  chatProviderId: string | null;
  /** Set the conversation's model (a provider id), or ``null`` for the default.
   * Applies from the next message; the "Switched to <model>" line is derived
   * from the turns' recorded models. */
  setChatProvider: (providerId: string | null) => void;

  toggle: (value?: boolean) => void;
  /** Open the panel and (optionally) pre-fill a suggested prompt. The entity the
   * copilot is looking at now comes from the screen-context registry, not here. */
  focus: (suggestedPrompt?: string) => void;
  reset: () => void;
  /** Abort the in-flight model turn, keeping whatever text arrived. */
  cancel: () => void;
  send: (workspaceSlug: string, content: string, context?: Record<string, unknown>) => Promise<void>;
  /** Upload a file dropped into the chat; returns its attachment reference. */
  uploadAttachment: (workspaceSlug: string, file: File) => Promise<TCopilotAttachment>;
  /** Record a freshly-uploaded attachment in the session list immediately. */
  addSessionAttachment: (attachment: TCopilotAttachment) => void;
  /** Re-run a failed assistant turn, replaying its user message or continuation. */
  retry: (workspaceSlug: string, turnId: string) => Promise<void>;
  /** Continue a turn that ran out of steps, replaying the conversation. */
  continueTurn: (workspaceSlug: string, turnId: string) => Promise<void>;
  /** Register the live translator so follow-up chips follow the user's language. */
  setTranslator: (translate?: (key: string, params?: Record<string, unknown>) => string) => void;
  approve: (workspaceSlug: string, actionId: string, argumentsOverride?: Record<string, unknown>) => Promise<void>;
  reject: (workspaceSlug: string, actionId: string, note?: string) => Promise<void>;
  /** Mark a proposed write as passed over, so the model hears "skipped". */
  skip: (workspaceSlug: string, actionId: string) => Promise<void>;
  /** Reset an expired card to pending with a fresh proposal timestamp. */
  repropose: (workspaceSlug: string, actionId: string) => Promise<void>;
  /** Undo an applied change, resolving a conflict with ``force`` when asked. */
  undo: (workspaceSlug: string, actionId: string, force?: boolean) => Promise<void>;
  /** Re-run an undone change, as the user. */
  redo: (workspaceSlug: string, actionId: string) => Promise<void>;
  /** Rate an assistant message up or down; sending the same rating clears it. */
  rateMessage: (workspaceSlug: string, turnId: string, rating: "up" | "down") => Promise<void>;
  /** Re-run a finished assistant answer in place, with the same context and the
   * conversation as it stood before the answer. */
  regenerate: (workspaceSlug: string, turnId: string) => Promise<void>;
  /** Edit a sent user message and resend it: everything after that message is
   * dropped (the confirmation happens in the panel), then the turn reruns. */
  editAndResend: (workspaceSlug: string, turnId: string, content: string) => Promise<void>;
  /** Persist the signed-in person's own on/off switch for an inline surface. */
  setSurfaceEnabled: (surface: TCopilotInlineSurface, enabled: boolean) => Promise<void>;
  /** Persist the workspace-admin allow switch for an inline surface (admins only). */
  setSurfaceWorkspaceEnabled: (surface: TCopilotInlineSurface, enabled: boolean) => Promise<void>;
  loadSession: (workspaceSlug: string) => Promise<void>;
  newChat: (workspaceSlug: string) => Promise<void>;
  /**
   * Place a visual shown in the conversation: into a work item, into a new page,
   * or saved to the Vault.
   *
   * Every target runs the server's own ``insert_visual`` proposal and approves it
   * at once — placing *is* the approval, and the write stays undoable like any
   * other. The visual is drawn for free; only this call writes anything.
   */
  placeVisual: (workspaceSlug: string, args: TPlaceVisualArgs) => Promise<TPlaceOutcome>;
  /**
   * The issue store a placed visual is written through (set once by the panel's
   * host); until then a Place that needs it says what is missing.
   */
  setIssueStore: (store: IPlaceIssueStore | null) => void;
  /** The work item the chat is on, or was last on, as a Place target. */
  rememberWorkItem: (context?: Record<string, unknown>) => void;
  /** How a saved page's notice links back to it (the route's project). */
  setRouteProjectId: (read: (() => string | undefined) | null) => void;
  /** The host's root store, so the store itself is known to be the live one. */
  setRoot: (root: { copilot: { sessionVersion: number } }) => void;
  /** Load the first page of the chat history list for the workspace (optionally searched). */
  listHistory: (workspaceSlug: string, search?: string) => Promise<void>;
  /** Load the next page of history and append it (infinite scroll). */
  loadMoreHistory: (workspaceSlug: string) => Promise<void>;
  /** Reopen a past chat: it becomes the active session (the current one is archived). */
  openSession: (workspaceSlug: string, sessionId: string) => Promise<void>;
  /** Rename a chat in the history list; an empty title restores the automatic one. */
  renameSession: (workspaceSlug: string, sessionId: string, title: string) => Promise<void>;
  /** Pin a chat to the top of the history (or unpin it). */
  setSessionPinned: (workspaceSlug: string, sessionId: string, isPinned: boolean) => Promise<void>;
  /** Delete a chat for good; deletes the open chat's session locally too. */
  deleteSession: (workspaceSlug: string, sessionId: string) => Promise<void>;
  /** Load the user's window-mode preference from the server (once per user). */
  loadWindowSettings: () => Promise<void>;
  /** Persist a changed window mode to the server and update the live panel. */
  setMode: (mode: TCopilotWindowMode) => Promise<void>;
  /** Persist a changed dock side to the server and update the live panel. */
  setDockSide: (side: TCopilotDockSide) => Promise<void>;
  /** Persist how the thinking block is shown (collapsed / expanded / hidden). */
  setReasoningDisplay: (value: TReasoningDisplay) => Promise<void>;
  /** Persist whether approval cards show before/after diffs by default. */
  setAlwaysShowDiffs: (value: boolean) => Promise<void>;
  /** Collapse the panel back to the launcher, keeping the conversation. */
  minimise: () => void;
  /** Re-open the panel from the launcher (aliases toggle(true)). */
  restore: () => void;
  /** Clear the "something finished while minimised" attention flag. */
  clearAttention: () => void;
  /** Clear the one-shot focus-input request after the panel has honoured it. */
  clearFocusRequest: () => void;
  /** Persist a docked-panel resize locally (per device, not server). */
  setDockedWidth: (width: number) => void;
  /** Open/close one card's edit form in the batch, kept across re-renders. */
  setEditFormExpanded: (actionId: string, expanded: boolean) => void;
  /** Store one card's edited draft values, kept across re-renders. */
  setEditFormDraft: (actionId: string, draft: Record<string, unknown>) => void;
}

export class CopilotStore implements ICopilotStore {
  isOpen = false;
  isStreaming = false;
  isApplyingDecision = false;
  turns: TCopilotTurn[] = [];
  /**
   * Bumped on every streamed delta. ``turns`` is ``observable.ref`` and a delta
   * mutates ``turn.content`` in place, so nothing else tells an ``observer`` to
   * re-render; the panel reads this so the answer paints as each token arrives.
   */
  streamTick = 0;
  abortController: AbortController | null = null;
  workspaceSlug: string | null = null;
  isLoadingSession = false;
  sessionLoadError: string | null = null;
  historyLoadError: string | null = null;
  sessionId: string | null = null;
  sessionVersion = 0;
  sessionAttachments: TCopilotSessionAttachment[] = [];
  sessionDocuments: TCopilotDocument[] = [];
  summaryMessageCount = 0;
  sessions: TAICopilotSessionSummary[] = [];
  isLoadingHistory = false;
  isLoadingMoreHistory = false;
  historyTotal = 0;
  historyHasMore = false;
  historySearch = "";
  suggestedPrompt: string | undefined = undefined;
  mode: TCopilotWindowMode = "docked";
  dockSide: TCopilotDockSide = "right";
  alwaysShowDiffs = true;
  reasoningDisplay: TReasoningDisplay = "collapsed";
  selectionSuggestionsEnabled = true;
  surfaces: TCopilotSurfaceState = readSurfaceState();
  /** The person's own switches when the settings last loaded, for the admin view. */
  surfaceOverrides: Record<TCopilotInlineSurface, boolean> = readPersonalSurfaceState();
  minimised = false;
  isLoadingWindowSettings = false;
  dockedWidth = readDockedWidth();
  focusInputOnOpen = false;
  /** Per-proposal edit-form UI state (open/closed + draft values), by proposal id. */
  editForms: Record<string, TCopilotEditFormState> = {};
  /** The provider id the user picked for this conversation in the model picker. */
  chatProviderId: string | null = null;
  /** A turn finished while the panel was minimised; cleared on open. */
  _finishedWhileMinimised = false;
  /** Open agent suggestions, from the last badge refresh. */
  pendingSuggestionCount = 0;
  private expiryTimer: ReturnType<typeof setInterval> | null = null;
  /** The context of the last sent turn, replayed so a retry sees the same entity. */
  private lastContext: Record<string, unknown> | undefined = undefined;
  /** The session switch in flight, if any (load, new chat, or open a past chat).
   * ``send`` awaits it so a message typed while the panel is still loading is
   * sent with that chat's history and saved after it instead of being wiped when
   * the switch's payload replaces ``turns``. */
  private loadPromise: Promise<void> | null = null;
  /** Bumped by the most recent switch request, so an older switch that lands
   * late (completed or failed) never overwrites the chat the user switched to. */
  private switchToken = 0;
  /** Cancels a send that is still waiting on a session switch (no stream yet). */
  private pendingSendCancel: (() => void) | null = null;
  /** The work item last looked at, so a Place with none open still has a target. */
  private lastWorkItemIdentifier: string | undefined = undefined;
  /** The issue store the panel's host supplied, for writing a placed visual. */
  private issues: IPlaceIssueStore | null = null;
  /**
   * Where a Place opens the page it saved. Supplied by the panel's host (it knows
   * the route's project); absent elsewhere, which only means the notice says
   * "Saved as a page" with no link.
   */
  private routeProjectId: (() => string | undefined) | null = null;
  /**
   * The app's root store, so a queued save reads the session version *when it
   * runs*. This store is a singleton, so a test or a second mount gets a fresh
   * `CopilotStore` while a message from the previous one may still be queued:
   * reading `this.sessionVersion` would then be stale and the save 409s.
   */
  private root: { copilot: { sessionVersion: number } } | null = null;
  /** The server id of the in-flight background turn, so Stop can cancel it. */
  private activeTurnId: string | null = null;
  /** The workspace the in-flight turn belongs to. */
  private activeTurnSlug: string | null = null;
  /** The live translator the follow-up chips use; English by default. */
  private translate: (key: string, params?: Record<string, unknown>) => string = defaultTranslator;

  /**
   * The same translator, for the client's own step lines: a key the default
   * copy does not know reads as nothing, so a step line can fall back to its
   * plain phrase instead of printing ``copilot.steps.proposing_a_change``.
   */
  private stepText = (key: string, params?: Record<string, unknown>): string => {
    const text = this.translate(key, params);
    return text === key ? "" : text;
  };

  constructor() {
    makeObservable(this, {
      isOpen: observable,
      isStreaming: observable,
      isApplyingDecision: observable,
      turns: observable.ref,
      streamTick: observable,
      abortController: observable.ref,
      workspaceSlug: observable,
      isLoadingSession: observable,
      sessionLoadError: observable,
      historyLoadError: observable,
      sessionId: observable,
      sessionVersion: observable,
      sessionAttachments: observable,
      sessionDocuments: observable,
      sessions: observable,
      isLoadingHistory: observable,
      isLoadingMoreHistory: observable,
      historyTotal: observable,
      historyHasMore: observable,
      historySearch: observable,
      suggestedPrompt: observable.ref,
      mode: observable,
      dockSide: observable,
      alwaysShowDiffs: observable,
      reasoningDisplay: observable,
      selectionSuggestionsEnabled: observable,
      surfaces: observable.ref,
      surfaceOverrides: observable.ref,
      minimised: observable,
      isLoadingWindowSettings: observable,
      dockedWidth: observable,
      focusInputOnOpen: observable,
      editForms: observable,
      chatProviderId: observable,
      _finishedWhileMinimised: observable,
      pendingSuggestionCount: observable,
      needsAttention: computed,
      toggle: action,
      focus: action,
      reset: action,
      cancel: action,
      send: action,
      retry: action,
      continueTurn: action,
      addSessionAttachment: action,
      approve: action,
      reject: action,
      skip: action,
      repropose: action,
      undo: action,
      redo: action,
      rateMessage: action,
      regenerate: action,
      editAndResend: action,
      setSurfaceEnabled: action,
      setSurfaceWorkspaceEnabled: action,
      loadSession: action,
      newChat: action,
      listHistory: action,
      loadMoreHistory: action,
      openSession: action,
      renameSession: action,
      setSessionPinned: action,
      deleteSession: action,
      loadWindowSettings: action,
      setMode: action,
      setDockSide: action,
      setAlwaysShowDiffs: action,
      setSelectionSuggestionsEnabled: action,
      minimise: action,
      restore: action,
      clearAttention: action,
      loadSuggestionCount: action,
      setSuggestionCount: action,
      clearFocusRequest: action,
      setDockedWidth: action,
      setEditFormExpanded: action,
      setEditFormDraft: action,
      setChatProvider: action,
      applyEventToNextTurn: action,
      pushStep: action,
      expireOverdueCards: action,
    });
    this.startExpiryTimer();
  }

  /**
   * Whether the launcher should show its badge: a chat card is waiting for a
   * decision, a turn finished while minimised, or an agent has posted a
   * suggestion to the inbox. Agent suggestions live on the server (they arrive
   * while the panel is closed), so ``loadSuggestionCount`` refreshes them; the
   * launcher also refreshes on mount, which is the page load.
   */
  get needsAttention(): boolean {
    if (this._finishedWhileMinimised) return true;
    if (this.pendingSuggestionCount > 0) return true;
    return this.turns.some((turn) => turn.actions.some((card) => card.status === "waiting"));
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
    const next = value ?? !this.isOpen;
    this.isOpen = next;
    this.minimised = !next;
    // Closing the panel drops any lingering suggested prompt so a later open
    // does not resurrect an old "Ask about this" prompt.
    if (!next) {
      this.suggestedPrompt = undefined;
    } else {
      // Opening the panel clears the "finished while minimised" flag. It never
      // steals focus: a toggle/launcher open leaves the page where it was.
      this._finishedWhileMinimised = false;
      this.focusInputOnOpen = false;
    }
  };

  /**
   * Open the panel and (optionally) pre-fill a suggested prompt. The prompt stays
   * until the panel closes (``toggle(false)``) or is reset, so the input keeps it
   * across an open/close cycle; a fresh ask always re-sets it. The entity the
   * user is looking at is carried by the screen-context registry instead. This is
   * the *focus input* path (Ask-copilot button, or the focus-input shortcut), so
   * it also asks the panel to focus the textarea.
   */
  focus = (suggestedPrompt?: string) => {
    this.suggestedPrompt = suggestedPrompt;
    this.isOpen = true;
    this.minimised = false;
    this._finishedWhileMinimised = false;
    this.focusInputOnOpen = true;
  };

  /** Collapse to the launcher without losing the conversation or the running turn. */
  minimise = () => {
    this.isOpen = false;
    this.minimised = true;
  };

  /** Re-open the panel from the launcher. */
  restore = () => {
    this.isOpen = true;
    this.minimised = false;
    this._finishedWhileMinimised = false;
  };

  /** Clear the "finished while minimised" attention flag (e.g. on open). */
  clearAttention = () => {
    this._finishedWhileMinimised = false;
  };

  /**
   * Refresh the inbox badge from the server. Agent suggestions arrive while the
   * panel is closed, so the launcher asks for the open count when it mounts and
   * whenever the inbox decides something. A failed refresh keeps the last count
   * rather than flashing the badge away.
   */
  loadSuggestionCount = async (workspaceSlug: string) => {
    if (!workspaceSlug) return;
    try {
      const data = await copilotService.getCopilotSuggestionCount(workspaceSlug);
      runInAction(() => {
        this.pendingSuggestionCount = data?.count?.total ?? 0;
      });
    } catch {
      // Best-effort: the badge is a hint, never a blocker for the chat.
    }
  };

  /** Set the badge from a response the inbox already fetched (no extra request). */
  setSuggestionCount = (count: number) => {
    this.pendingSuggestionCount = Math.max(0, count);
  };

  /** Clear the one-shot focus-input request after the panel has honoured it. */
  clearFocusRequest = () => {
    this.focusInputOnOpen = false;
  };

  /**
   * Load the user's window-mode preference from the server. Refreshes on every
   * call (used once at app start and again if a settings save reports a different
   * value), falling back to the docked-right default if the server is unreachable.
   */
  loadWindowSettings = async () => {
    this.isLoadingWindowSettings = true;
    try {
      const settings = await copilotService.getUserCopilotSettings();
      runInAction(() => {
        const surfaces = settings as TCopilotSurfaceSettings;
        this.mode = settings.mode ?? "docked";
        this.dockSide = settings.dock_side ?? "right";
        this.alwaysShowDiffs = settings.always_show_diffs ?? true;
        this.reasoningDisplay = settings.reasoning_display ?? "collapsed";
        this.selectionSuggestionsEnabled = settings.selection_suggestions_enabled ?? true;
        this.surfaces = readSurfaceState(surfaces);
        this.surfaceOverrides = readPersonalSurfaceState(surfaces);
      });
    } catch {
      // Keep the current value; defaults already stand in.
    } finally {
      runInAction(() => {
        this.isLoadingWindowSettings = false;
      });
    }
  };

  /** Persist a changed window mode; updates the live panel and settings at once. */
  setMode = async (mode: TCopilotWindowMode) => {
    // Optimistic: reflect immediately, reconcile on failure.
    runInAction(() => {
      this.mode = mode;
    });
    try {
      const saved = await copilotService.updateUserCopilotSettings({ mode });
      runInAction(() => {
        this.mode = saved.mode ?? mode;
        this.dockSide = saved.dock_side ?? this.dockSide;
      });
    } catch {
      // The optimistic value stays; a later loadWindowSettings reconciles.
    }
  };

  /** Persist a docked-panel resize locally (per device, not server). */
  setDockedWidth = (width: number) => {
    this.dockedWidth = Math.min(Math.max(width, DOCKED_MIN_WIDTH), DOCKED_MAX_WIDTH);
    if (typeof window === "undefined") return;
    try {
      window.localStorage.setItem(DOCKED_WIDTH_KEY, String(this.dockedWidth));
    } catch {
      // Ignore quota/private-mode failures.
    }
  };

  /** Open/close one card's edit form in the batch. Idempotent per proposal id. */
  setEditFormExpanded = (actionId: string, expanded: boolean) => {
    const entry = this.editForms[actionId] ?? { expanded: false, draft: {} };
    this.editForms[actionId] = { ...entry, expanded };
  };

  /** Store one card's edited draft values, keeping the open/closed flag. */
  setEditFormDraft = (actionId: string, draft: Record<string, unknown>) => {
    const entry = this.editForms[actionId] ?? { expanded: false, draft };
    this.editForms[actionId] = { ...entry, draft };
  };

  /** Set the conversation's model (a provider id), or ``null`` for the default.
   * Applies from the next message; a turn already running keeps its model. The
   * "Switched to <model>" line is derived from the turns' recorded models, so
   * nothing is faked here. */
  setChatProvider = (providerId: string | null) => {
    this.chatProviderId = providerId;
  };

  /** Persist a changed dock side; updates the live panel and settings at once. */
  setDockSide = async (side: TCopilotDockSide) => {
    runInAction(() => {
      this.dockSide = side;
    });
    try {
      const saved = await copilotService.updateUserCopilotSettings({ dock_side: side });
      runInAction(() => {
        this.mode = saved.mode ?? this.mode;
        this.dockSide = saved.dock_side ?? side;
      });
    } catch {
      // Keep the optimistic value.
    }
  };

  /** Persist how the thinking block is shown (collapsed / expanded / hidden). */
  setReasoningDisplay = async (value: TReasoningDisplay) => {
    runInAction(() => {
      this.reasoningDisplay = value;
    });
    try {
      const saved = await copilotService.updateUserCopilotSettings({ reasoning_display: value });
      runInAction(() => {
        this.reasoningDisplay = saved.reasoning_display ?? value;
      });
    } catch {
      // Keep the optimistic value.
    }
  };

  /** Persist whether approval cards show before/after diffs by default. */
  setAlwaysShowDiffs = async (value: boolean) => {
    runInAction(() => {
      this.alwaysShowDiffs = value;
    });
    try {
      const saved = await copilotService.updateUserCopilotSettings({ always_show_diffs: value });
      runInAction(() => {
        this.alwaysShowDiffs = saved.always_show_diffs ?? value;
      });
    } catch {
      // Keep the optimistic value.
    }
  };

  /** Persist whether the selection dropdown offers inferred suggestions. */
  setSelectionSuggestionsEnabled = async (value: boolean) => {
    runInAction(() => {
      this.selectionSuggestionsEnabled = value;
    });
    try {
      const saved = await copilotService.updateUserCopilotSettings({ selection_suggestions_enabled: value });
      runInAction(() => {
        this.selectionSuggestionsEnabled = saved.selection_suggestions_enabled ?? value;
      });
    } catch {
      // Keep the optimistic value; a later loadWindowSettings reconciles.
    }
  };

  /**
   * Persist the person's own switch for an inline surface. Optimistic: the
   * surface flips at once (and the panel stops/restarts showing it), then the
   * server's effective state reconciles it. A failure reverts so a switch that
   * could not be saved never pretends it was.
   */
  setSurfaceEnabled = async (surface: TCopilotInlineSurface, enabled: boolean) => {
    const previous = this.surfaces;
    const previousOverrides = this.surfaceOverrides;
    runInAction(() => {
      this.surfaces = { ...previous, [surface]: enabled };
      this.surfaceOverrides = { ...previousOverrides, [surface]: enabled };
    });
    try {
      const saved = await copilotService.updateUserCopilotSettings({
        [SURFACE_SETTING_KEY[surface]]: enabled,
      } as TCopilotUserCopilotSettingsUpdate);
      runInAction(() => {
        this.surfaces = readSurfaceState(saved as TCopilotSurfaceSettings);
        this.surfaceOverrides = readPersonalSurfaceState(saved as TCopilotSurfaceSettings);
      });
    } catch {
      runInAction(() => {
        this.surfaces = previous;
        this.surfaceOverrides = previousOverrides;
      });
    }
  };

  /** Persist the workspace-admin allow switch for an inline surface (admins only). */
  setSurfaceWorkspaceEnabled = async (surface: TCopilotInlineSurface, enabled: boolean) => {
    const previous = this.surfaces;
    const previousOverrides = this.surfaceOverrides;
    runInAction(() => {
      // The admin switch only closes the surface: a person's own off stays off.
      this.surfaces = { ...previous, [surface]: enabled ? this.surfaces[surface] : false };
    });
    try {
      const saved = await copilotService.updateUserCopilotSettings({
        [SURFACE_WORKSPACE_SETTING_KEY[surface]]: enabled,
      } as TCopilotUserCopilotSettingsUpdate);
      runInAction(() => {
        this.surfaces = readSurfaceState(saved as TCopilotSurfaceSettings);
        this.surfaceOverrides = readPersonalSurfaceState(saved as TCopilotSurfaceSettings);
      });
    } catch {
      runInAction(() => {
        this.surfaces = previous;
        this.surfaceOverrides = previousOverrides;
      });
    }
  };

  reset = () => {
    this.abortController?.abort();
    this.abortController = null;
    this.turns = [];
    this.isStreaming = false;
    this.isApplyingDecision = false;
    this.sessionId = null;
    this.sessionVersion = 0;
    this.sessionAttachments = [];
    this.sessionDocuments = [];
    this.suggestedPrompt = undefined;
    this.editForms = {};
    if (this.workspaceSlug) {
      writeContext(this.workspaceSlug, undefined);
      this.lastContext = undefined;
    }
  };

  cancel = () => {
    this.abortController?.abort();
    // A send that is still waiting on a session switch has no stream yet, so
    // there is no controller to abort: cancel its wait and settle it as a
    // stopped turn right here (no model call), releasing the busy state at once.
    const pending = this.pendingSendCancel;
    if (pending && !this.abortController) {
      this.pendingSendCancel = null;
      pending();
      return;
    }
    // A background turn also needs a server-side flag set, so it stops between
    // chunks even if the client never reads another event.
    const turnId = this.activeTurnId;
    const slug = this.activeTurnSlug;
    if (turnId && slug) void copilotService.cancelCopilotTurn(slug, turnId).catch(() => {});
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
   * The conversation up to (and excluding) a given turn. Used by Regenerate and
   * Edit and resend so the model sees history as it stood *before* the answer
   * being replaced, never the answer itself or anything after it.
   */
  private historyUpTo = (turn: TCopilotTurn): TAICopilotMessage[] => {
    const list = this.turns as unknown as { id: string; role: "user" | "assistant"; content: string }[];
    const out: TAICopilotMessage[] = [];
    for (const entry of list) {
      // Everything before the turn being replaced, never the turn itself.
      if (entry.id === turn.id) return out;
      if (entry.content.trim().length > 0) out.push({ role: entry.role, content: entry.content });
    }
    // The turn is no longer in the transcript: replay nothing rather than the
    // whole conversation, which would feed the very answer being replaced.
    return [];
  };

  /**
   * Read-tool results from completed turns, replayed so a follow-up question
   * about an item already read does not re-fetch it. The server compacts and
   * trims this to the token budget.
   */
  private readMemory = (): { tool: string; result: Record<string, unknown> }[] =>
    this.turns
      .filter((turn) => turn.role === "assistant" && turn.state === "complete")
      .flatMap((turn) => turn.toolResults.map((entry) => ({ tool: entry.tool, result: entry.result })));

  /**
   * The conversation's visuals, deduplicated by content.
   *
   * They go back with every turn so the assistant message the server stores can
   * render them: showing a diagram costs nothing, and placing it is the user's
   * own approved write (see ``placeVisual``).
   */
  private visualHistory = (): TCopilotVisual[] => {
    const seen = new Set<string>();
    const visuals: TCopilotVisual[] = [];
    for (const turn of this.turns) {
      if (turn.role !== "assistant") continue;
      for (const fence of visualFences(turn.content)) {
        const visual = visualFromFence(fence.code, fence.language, fence.caption);
        if (!visual) continue;
        const key = visualKey(visual);
        if (seen.has(key)) continue;
        seen.add(key);
        visuals.push(visual);
      }
    }
    return visuals.slice(-MAX_HISTORY_VISUALS);
  };

  /** The project the chat runs in: the last turn's screen context, else the route. */
  private projectId = (): string | undefined =>
    screenLayers(this.lastContext).find((layer) => layer?.type === "project" && layer.id)?.id ??
    this.routeProjectId?.();

  /** The translation function the follow-up chips use (registered by the panel). */
  setTranslator = (translate?: (key: string, params?: Record<string, unknown>) => string) => {
    if (!translate) return;
    // Not observable state: it is a function the store only reads at settle
    // time, and an action so the panel may register it from a React effect.
    runInAction(() => {
      this.translate = translate;
    });
  };

  /** What a settled turn did, as the input the follow-up rules read. */
  private followUpInput = (turn: TCopilotTurn): TCopilotSuggestionInput => ({
    content: turn.content,
    toolResults: turn.toolResults,
    proposedTools: turn.actions.map((card) => card.tool).filter((tool) => Boolean(tool)),
    contextLabel: turn.contextLabel,
  });

  /** Compact activity lines shown while a turn works; no blank chat. */
  pushStep = (turn: TCopilotTurn, text: string, seq?: string) => {
    // An empty caption (an unknown client-step key) is a bug, not a filler line.
    if (!text.trim()) return;
    runInAction(() => this.appendPart(turn, "step", text, seq));
  };

  /**
   * Add text to the timeline. Only a thought grows (the model streams it in
   * pieces); every step is its own line, so two steps never read as one run-on
   * sentence.
   */
  private appendPart = (
    turn: TCopilotTurn,
    kind: TCopilotTurnPart["kind"],
    text: string,
    // The turn's sequence number, when the server assigned one to the event that
    // produced this part. Client-initiated steps (proposing a card) have none.
    seq: string | undefined = undefined,
    // ``true``: a placeholder; a string: a placeholder filed under that tool
    // call's id, so the server's line for the call finds it.
    placeholder: boolean | string = false
  ): TCopilotTurnPart => {
    const parts = turn.parts ?? [];
    const last = parts[parts.length - 1];
    if (kind === "thought" && last && last.kind === "thought") {
      last.text += text;
      return last;
    }
    const part: TCopilotTurnPart = {
      // Two steps can arrive in the same millisecond: the counter keeps ids
      // unique, so nothing ever replaces the wrong line.
      id: typeof placeholder === "string" ? `step-call-${placeholder}` : `part-${Date.now()}-${(partCounter += 1)}`,
      kind,
      text,
      seq,
      placeholder: placeholder !== false,
      callId: typeof placeholder === "string" ? placeholder : undefined,
    };
    // A resume replays events from ``last_id``; keep parts ordered by sequence so
    // a dropped connection that re-delivers an earlier event cannot reorder the
    // timeline. Parts without a seq (client-initiated steps) sort last.
    // oxlint-disable-next-line unicorn/no-array-sort -- fresh array; toSorted needs es2023
    turn.parts = [...parts, part].sort((a, b) => (a.seq ?? "\uffff").localeCompare(b.seq ?? "\uffff"));
    if (kind === "step") this.mirrorSteps(turn);
    return part;
  };

  /** ``steps``: the timeline's step parts, recent only, for readers of a turn. */
  private mirrorSteps = (turn: TCopilotTurn) => {
    turn.steps = (turn.parts ?? []).filter((entry) => entry.kind === "step").slice(-8);
  };

  /**
   * The server's specific line for a tool call (``callId`` is the call's id).
   * It takes over the generic placeholder the client pushed for that call; with
   * no id from the server, the most recent placeholder still standing. Returns
   * false (nothing to replace) and the line is then added as a new step.
   */
  private upgradeStep = (turn: TCopilotTurn, callId: string | undefined, text: string): boolean => {
    const parts = turn.parts ?? [];
    // A replaced line stops being a placeholder, so it is never matched twice.
    const part = callId
      ? parts.find((candidate) => candidate.id === `step-call-${callId}` && isPlaceholderStep(candidate))
      : parts.reduce<TCopilotTurnPart | undefined>(
          (found, candidate) => (isPlaceholderStep(candidate) ? candidate : found),
          undefined
        );
    if (!part) return false;
    runInAction(() => {
      part.text = text;
      part.placeholder = false;
      this.mirrorSteps(turn);
    });
    return true;
  };

  /** The step naming a tool call, so its line can own the call and its result. */
  private stepForCall = (turn: TCopilotTurn, callId: string | undefined): TCopilotTurnPart | undefined => {
    if (typeof callId !== "string" || !callId) return undefined;
    return (turn.parts ?? []).find((part) => part.kind === "step" && part.callId === callId);
  };

  /** The line just added by ``pushStep``, so its caller can give it the call. */
  private lastStep = (turn: TCopilotTurn): TCopilotTurnPart | undefined => {
    const parts = turn.parts ?? [];
    for (let index = parts.length - 1; index >= 0; index -= 1) {
      if (parts[index].kind === "step") return parts[index];
    }
    return undefined;
  };

  /** Stream a thought piece into the timeline, starting a new one after a step. */
  private appendThought = (turn: TCopilotTurn, text: string, seq?: string) => {
    this.appendPart(turn, "thought", text, seq);
  };

  applyEventToNextTurn = (workspaceSlug: string, event: unknown, turnId: string) => {
    const turn = this.findTurn(turnId);
    if (!turn) return;
    const e = event as TAICopilotStreamEvent;
    // A resume after a dropped connection replays events from ``last_id``; the
    // same event can arrive twice (a stale cursor) and two events can arrive
    // out of order. Dedup on the exact stream entry id (``seenSeqs``) and let
    // ``appendPart`` sort by seq, so the timeline is identical either way.
    if (e.seq) {
      if (!turn.seenSeqs) turn.seenSeqs = new Set<string>();
      if (turn.seenSeqs.has(e.seq)) return;
      turn.seenSeqs.add(e.seq);
    }
    if (e.type === "text_delta" && e.text) {
      turn.content += e.text;
      // ``turns`` is observable.ref and this mutates in place: without the tick
      // the answer would appear in one lump when the turn settles.
      runInAction(() => {
        this.streamTick += 1;
      });
    } else if (e.type === "reasoning_delta" && e.text) {
      // The model's own working, streaming into the latest thought of the
      // timeline (a new one starts after any step that interrupted it).
      this.appendThought(turn, e.text, e.seq);
      runInAction(() => {
        this.streamTick += 1;
      });
    } else if (e.type === "reasoning_done") {
      // The thought finished: stamp its duration for "Thought for 12s", on the
      // latest thought (the one that just ended).
      const parts = turn.parts ?? [];
      for (let index = parts.length - 1; index >= 0; index -= 1) {
        if (parts[index].kind !== "thought") continue;
        parts[index].seconds = typeof e.seconds === "number" ? e.seconds : undefined;
        break;
      }
    } else if (e.type === "step" && e.text) {
      // Plumbing a person must not narrate — the tool is being loaded, not
      // doing their work. It stays out of the timeline; the admin debug view
      // (built from the stored timeline) still lists it.
      if (e.internal) return;
      // A specific activity line from the server. It carries the tool call's
      // id, so it replaces that call's generic placeholder rather than adding
      // a second line for it, and keeps the id so the call's result can land on
      // this same line when it arrives.
      const upgraded = this.upgradeStep(turn, e.call_id, e.text);
      if (!upgraded) this.pushStep(turn, e.text, e.seq);
      const line = upgraded ? this.stepForCall(turn, e.call_id) : this.lastStep(turn);
      if (line && e.call_id) line.callId = e.call_id;
      if (line && e.tool) line.tool = e.tool;
      if (line && e.document_id) line.documentId = e.document_id;
      if (line && e.section) line.section = e.section;
    } else if (e.type === "tool_call_proposed" && e.action) {
      turn.actions.push({
        ...e.action,
        status: "waiting",
        proposed_at: e.action.proposed_at ?? new Date().toISOString(),
      });
      // The step is the user's language, not a fixed English sentence; the
      // server streams a specific line per call right after it.
      this.pushStep(turn, clientStep(this.stepText, "proposing_a_change"), e.seq);
    } else if (e.type === "plan_proposed" && e.plan) {
      // A grouped job: each step becomes a card, and the plan id is recorded so
      // the decision can carry ``plan_id`` and the server runs the steps in order.
      turn.planId = e.plan.id;
      for (const step of e.plan.steps) {
        turn.actions.push({
          ...step,
          status: "waiting",
          proposed_at: step.proposed_at ?? new Date().toISOString(),
        });
      }
      this.pushStep(turn, clientStep(this.stepText, "proposing_a_plan", { count: e.plan.steps.length }), e.seq);
    } else if (e.type === "tool_result") {
      turn.toolResults.push({
        id: e.id ?? `${e.tool}-${Date.now()}`,
        tool: e.tool ?? "",
        result: e.result ?? {},
        arguments: e.arguments ?? {},
      });
      // A result settles on the line that names its call, so a step opens to
      // show what was asked and what came back. Only when no line names this
      // call (an older transcript, a refused write) does it stand on its own —
      // and then it is built from the tool's plain action and target, never a
      // generic placeholder.
      runInAction(() => {
        const line = this.stepForCall(turn, e.id);
        if (line) {
          line.tool = e.tool ?? line.tool;
          line.arguments = e.arguments ?? line.arguments;
          line.result = e.result ?? {};
          return;
        }
        // No line names this call yet, so a fallback line stands in — filed
        // under the call id so the server's specific line for the same call
        // replaces it rather than adding a second (this is the placeholder the
        // removed "looking something up" used to be). Its caption is the tool's
        // plain action and target; an empty caption (unknown tool) is skipped.
        const caption = lookupLabel(this.translate, { tool: e.tool, arguments: e.arguments });
        if (!caption.trim()) return;
        this.appendPart(turn, "step", caption, e.seq, e.id ?? true);
        const added = this.lastStep(turn);
        if (added) {
          added.tool = e.tool;
          added.arguments = e.arguments;
          added.result = e.result ?? {};
        }
      });
    } else if (e.type === "budget_exhausted") {
      // The step budget ran out; mark the turn so the panel can offer Continue.
      turn.budgetExhausted = true;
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
          card.undoable = e.undoable;
          card.undone = false;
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
      // A turn the server finished narrating as "done" normally completes; one
      // that carried a stop flag is marked stopped instead, so the panel renders
      // the "Stopped." note and never offers the idiomatic follow-ups (thumb,
      // Continue) on a turn the user cut short. The activity dots are cleared
      // once the turn settles, so the finished answer reads clean.
      turn.state = e.stopped ? "stopped" : "complete";
      if (e.stopped) turn.stopped = true;
      turn.steps = [];
      // The model (and provider) this turn ran on, so the live turn shows the
      // "Switched to <model>" line at once, without a reload.
      if (typeof e.model === "string" && e.model) turn.model = e.model;
      if (typeof e.provider_id === "string" && e.provider_id) turn.providerId = e.provider_id;
      // A settled answer offers its follow-ups; a stopped or failed one does not,
      // and Resend/Regenerate clear them while the rerun streams.
      turn.followUps =
        turn.state === "complete" ? copilotFollowUps(this.translate, this.followUpInput(turn)) : undefined;
    } else if (e.type === "stopped") {
      turn.stopped = true;
      turn.state = "stopped";
      turn.steps = [];
    }
    // Persist the evolving transcript so a mid-turn reload keeps cards.
    if (turn.state !== "streaming" || e.type === "done" || e.type === "tool_call_proposed") {
      this.persist(workspaceSlug);
    }
  };

  setIssueStore = (store: IPlaceIssueStore | null) => {
    runInAction(() => {
      this.issues = store;
    });
  };

  setRouteProjectId = (read: (() => string | undefined) | null) => {
    this.routeProjectId = read;
  };

  /** The panel's host tells the store which instance is the live one. */
  setRoot = (root: { copilot: { sessionVersion: number } }) => {
    this.root = root;
  };

  /**
   * Remember which work item (and project) the chat is looking at. The screen
   * context lists its layers most-specific first, so a work-item layer is the
   * one the person has open right now; with none, the last one seen stands.
   */
  rememberWorkItem = (context?: Record<string, unknown>) => {
    // A Place right after a turn reads the same context the turn recorded.
    if (context && context !== this.lastContext) this.lastContext = context;
    const open = screenLayers(context).find((layer) => layer?.type === "work_item" && layer.id);
    if (open?.id) this.lastWorkItemIdentifier = open.id;
  };

  /**
   * Run one Place request: a fresh ``insert_visual`` proposal, the conversation
   * it belongs to, and the approval that runs it.
   *
   * The proposal is minted by the server exactly as it would be for the model,
   * which is what makes a placed visual identical to a written one — and what
   * makes the write appear in the change history and undo like any other. It is
   * approved immediately: placing is the approval, so no second card appears.
   */
  private runPlaceProposal = async (
    workspaceSlug: string,
    args: Record<string, unknown>
  ): Promise<{ ok: true; result: Record<string, unknown> } | { ok: false; error: string }> => {
    let proposalId: string;
    try {
      const proposal = await copilotService.createCopilotProposal(workspaceSlug, {
        tool: "insert_visual",
        arguments: args,
        messages: this.history(),
      });
      proposalId = String(proposal?.id ?? "");
      if (!proposalId) return { ok: false, error: "The visual could not be prepared." };
    } catch (caught) {
      return { ok: false, error: this.errorMessage(caught, "The visual could not be prepared.") };
    }

    let applied: Record<string, unknown> | null = null;
    let failure = "";
    try {
      await copilotService.resumeCopilotTurn(
        workspaceSlug,
        {
          messages: this.history(),
          turn: { id: `place-${proposalId}`, content: "", actions: [], tool_results: [] },
          decision: { outcomes: [{ id: proposalId, approved: true }] },
          imported_visuals: this.visualHistory(),
        },
        {
          onEvent: (event) => {
            if (event.type !== "card_status" || event.id !== proposalId) return;
            if (event.status === "applied") applied = event.result as Record<string, unknown>;
            if (event.status === "failed") failure = event.error;
          },
        }
      );
    } catch (caught) {
      return { ok: false, error: this.errorMessage(caught, "The visual could not be placed.") };
    }
    if (failure) return { ok: false, error: failure };
    if (applied === null) return { ok: false, error: "The visual could not be placed." };
    const error = (applied as { error?: unknown }).error;
    if (typeof error === "string" && error) return { ok: false, error };
    return { ok: true, result: applied };
  };

  placeVisual = async (workspaceSlug: string, args: TPlaceVisualArgs): Promise<TPlaceOutcome> => {
    const outcome = await this.placeVisualNow(workspaceSlug, args);
    // The place menu's state lives here too, so two menus for the same visual and
    // a re-render all read one answer: working, placed, or why it failed.
    placeStore.set(visualKey(args.source), { busy: null, notice: outcome.message, failed: !outcome.ok });
    return outcome;
  };

  private placeVisualNow = async (workspaceSlug: string, args: TPlaceVisualArgs): Promise<TPlaceOutcome> => {
    const { source, target, caption } = args;
    const projectId = this.projectId();

    if (target === "work_item") {
      this.rememberWorkItem(this.lastContext);
      const identifier = args.identifier?.trim() || this.lastWorkItemIdentifier;
      if (!identifier) return { ok: false, message: "Open a work item, then place the visual in it." };
      // The block is the copilot's own (``mode: "prepare"`` returns it and writes
      // nothing), so a placed visual is byte-identical to one the model wrote.
      const prepared = await this.runPlaceProposal(workspaceSlug, {
        ...insertVisualArguments(source, identifier, caption),
        project_id: projectId,
        mode: "prepare",
      });
      if (!prepared.ok) return { ok: false, message: prepared.error };
      const block = typeof prepared.result.block === "string" ? prepared.result.block : "";
      if (!block) return { ok: false, message: "The visual could not be prepared." };

      const issues = this.issues;
      if (!issues || !projectId) return { ok: false, message: "The copilot cannot reach the issue store here." };
      const issue = issues.getIssueByIdentifier?.(identifier);
      if (!issue?.id) {
        return { ok: false, message: `Could not find ${identifier} in this project. Open it, then place it again.` };
      }
      try {
        // The one way the app writes a description: the issue store updates the
        // item it has loaded and patches it, so the screen behind the chat refreshes.
        await issues.updateIssue(workspaceSlug, projectId, issue.id, {
          description_html: `${issue.description_html ?? "<p></p>"}${block}`,
        });
      } catch (caught) {
        return { ok: false, message: this.errorMessage(caught, "The visual could not be placed.") };
      }
      return { ok: true, message: `Placed in ${identifier}. Undo it from the copilot change history.` };
    }

    const common = {
      kind: source.kind,
      project_id: projectId,
      caption: caption?.trim() || source.caption,
      ...(source.kind === "mermaid" ? { mermaid: source.diagram } : {}),
      ...(source.kind === "chart" ? { chart: source.chart } : {}),
      ...(source.kind === "html" ? { html: source.html } : {}),
    };

    if (target === "page") {
      const placed = await this.runPlaceProposal(workspaceSlug, {
        ...common,
        target: "page",
        name: visualPageName(source),
      });
      if (!placed.ok) return { ok: false, message: placed.error };
      const id = typeof placed.result.id === "string" ? placed.result.id : "";
      this.refreshPages(workspaceSlug);
      // A route, not a Markdown link: the notice renders it as a real link.
      const href = id && projectId ? `/${workspaceSlug}/projects/${projectId}/pages/${id}` : "";
      return { ok: true, message: href ? `Saved as a page. Open it here. ${href}` : "Saved as a page." };
    }

    // The Vault: the server's own storage writer (`store_document`) decides where
    // the file goes, so a document saved here is the same file a too-large inline
    // visual becomes — one writer, never a second copy of the markup.
    const saved = await this.runPlaceProposal(workspaceSlug, { ...common, target: "vault" });
    return saved.ok ? { ok: true, message: "Saved to the project Vault." } : { ok: false, message: saved.error };
  };

  send = async (workspaceSlug: string, content: string, context?: Record<string, unknown>) => {
    const attachments = Array.isArray(context?.attachments) ? (context.attachments as unknown[]) : [];
    const message = content.trim() || "Read the attached file(s) and tell me what they say.";
    if (this.isStreaming || (!message && attachments.length === 0)) return;
    // Take the busy state synchronously, before any await: a second message
    // sent while the session switch (or the load) is pending must be blocked,
    // and the composer shows the running state. Released in ``finally`` below.
    this.isStreaming = true;

    const userTurn: TCopilotTurn = {
      id: nextTurnId("user"),
      role: "user",
      content: message,
      state: "complete",
      actions: [],
      toolResults: [],
      steps: [],
      parts: [],
      contextLabel: copilotScreenLabel(context),
    };
    const assistantTurn: TCopilotTurn = {
      id: nextTurnId("assistant"),
      role: "assistant",
      content: "",
      state: "streaming",
      actions: [],
      toolResults: [],
      steps: [],
      parts: [],
      startedAt: Date.now(),
    };

    // Show the turn at once, then wait for a session switch that is still in
    // flight (load, new chat, or opening a past chat). That switch replaces
    // ``turns`` with the chat's messages, so the optimistic pair is re-anchored
    // after them — the message goes to the chat the user is switching to with
    // that chat's history, or to the chat that stays open if the switch failed.
    this.turns = [...this.turns, userTurn, assistantTurn];
    try {
      const pendingSwitch = this.loadPromise;
      if (pendingSwitch) {
        // Race the switch against Stop: a cancel while it is pending settles
        // this send as a stopped turn at once, without a model call.
        const cancelled = new Promise<"cancelled">((resolve) => {
          this.pendingSendCancel = () => resolve("cancelled");
        });
        let outcome: "cancelled" | "switched";
        try {
          outcome = await Promise.race([pendingSwitch.then(() => "switched" as const), cancelled]);
        } finally {
          this.pendingSendCancel = null;
        }
        if (outcome === "cancelled") {
          // The user's message stays in the chat; the assistant bubble is
          // marked stopped like a Stop mid-stream. Let the switch land so the
          // older history is saved too, then put the stopped turn back — but
          // only if that switch is still the current one: a newer switch owns
          // the chat now, and a stopped message for the old chat must not be
          // added to the other chat, saved, or touch its busy state.
          const cancelledTurn = assistantTurn;
          const switchToken = this.switchToken;
          void pendingSwitch.then(() => {
            if (!this.isCurrentSwitch(switchToken)) return undefined;
            runInAction(() => {
              cancelledTurn.state = "stopped";
              cancelledTurn.stopped = true;
              if (!this.findTurn(cancelledTurn.id)) this.turns = [...this.turns, userTurn, cancelledTurn];
              this.isStreaming = false;
            });
            this.persist(workspaceSlug);
            return undefined;
          });
          return;
        }
        // The switch replaced ``turns``; put the pair back after the chat's
        // messages. One that was already re-anchored (the switch's AbortError
        // aborted this send's wait, not dropped the turn) is left as it is.
        runInAction(() => {
          if (!this.findTurn(assistantTurn.id)) this.turns = [...this.turns, userTurn, assistantTurn];
        });
      }

      // The user turn is now part of ``turns``, so ``history()`` already carries
      // this message; appending it again would duplicate it.
      const history = this.history();
      const read_memory = this.readMemory();
      this.rememberWorkItem(context);

      // A new question retires the previous answer's follow-up chips, so only
      // the newest answer ever offers them.
      runInAction(() => {
        for (const previous of this.turns) {
          if (previous.role === "assistant" && previous.followUps) previous.followUps = undefined;
        }
      });

      this.lastContext = context;
      // Persist so a Retry after a reload replays into the same screen context.
      writeContext(workspaceSlug, context);

      await this.streamAssistantTurn(workspaceSlug, assistantTurn, history, read_memory, context);
    } finally {
      // ``streamAssistantTurn`` clears this itself on its normal paths; the
      // finally covers a failure before it (or if the switch threw despite
      // never rejecting) so the composer can never stay stuck busy.
      if (!this.abortController) this.isStreaming = false;
    }
  };

  /** Upload a file dropped into the chat; returns its attachment reference. */
  uploadAttachment = async (workspaceSlug: string, file: File): Promise<TCopilotAttachment> =>
    copilotService.uploadAttachment(workspaceSlug, file);

  /** Record a freshly-uploaded attachment in the session list, so the "Files in
   * this chat" list updates immediately instead of waiting for a reload. */
  addSessionAttachment = (attachment: TCopilotAttachment) => {
    const entry: TCopilotSessionAttachment = {
      id: attachment.attachment_id,
      name: attachment.name,
      type: attachment.type,
      size: attachment.size,
    };
    if (!this.sessionAttachments.some((existing) => existing.id === entry.id)) {
      this.sessionAttachments = [...this.sessionAttachments, entry];
    }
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
      // Start the turn in the background, then stream its events from Redis so a
      // dropped connection, reload or closed tab resumes instead of losing it.
      const { turn_id, pasted_attachments, documents } = await copilotService.startCopilotTurn(workspaceSlug, {
        messages,
        context,
        read_memory,
        imported_visuals: this.visualHistory(),
        provider_id: this.chatProviderId,
      });
      // An oversized paste became a chat attachment server-side; surface it as a
      // chip immediately so the user sees "Pasted text, N characters".
      if (Array.isArray(pasted_attachments)) {
        for (const attachment of pasted_attachments) {
          const entry: TCopilotSessionAttachment = {
            id: attachment.id,
            name: attachment.name,
            type: attachment.type,
            size: attachment.size,
            ...(attachment.characters !== undefined ? { characters: attachment.characters } : {}),
          };
          if (!this.sessionAttachments.some((existing) => existing.id === entry.id)) {
            this.sessionAttachments = [...this.sessionAttachments, entry];
          }
        }
      }
      // Stored documents belong to the whole conversation; keep the list current
      // so the document chips and their View pane reflect this turn's parking.
      if (Array.isArray(documents)) {
        const seen = new Set(this.sessionDocuments.map((entry) => entry.id));
        const next = [...this.sessionDocuments];
        for (const document of documents) {
          if (!seen.has(document.id)) {
            seen.add(document.id);
            next.push(document);
          }
        }
        this.sessionDocuments = next;
      }
      this.activeTurnId = turn_id;
      this.activeTurnSlug = workspaceSlug;
      await copilotService.streamCopilotTurnEvents(workspaceSlug, turn_id, {
        signal: controller.signal,
        onEvent: (event) => this.applyEventToNextTurn(workspaceSlug, event, turn.id),
      });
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
          // A user-initiated Stop aborts the stream; the turn is marked stopped,
          // never complete, so it keeps whatever partial answer arrived and the
          // panel shows the "Stopped." note instead of the finished-answer UI.
          current.state = "stopped";
          current.stopped = true;
        } else {
          current.state = "error";
          current.error = this.errorMessage(caught, "The copilot could not respond.");
        }
      });
    } finally {
      runInAction(() => {
        this.isStreaming = false;
        this.abortController = null;
        this.activeTurnId = null;
        this.activeTurnSlug = null;
        // A turn that settles while the panel is minimised raises the launcher badge.
        if (this.minimised) this._finishedWhileMinimised = true;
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

    const settled = turn.actions.filter((a) => a.status !== "waiting");
    if (settled.length > 0) {
      runInAction(() => {
        turn.state = "streaming";
        turn.error = undefined;
      });
      await this.resumeAfterDecision(workspaceSlug, turn);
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
      turn.startedAt = Date.now();
    });

    const history = this.history();
    const read_memory = this.readMemory();
    await this.streamAssistantTurn(workspaceSlug, turn, history, read_memory, this.lastContext);
  };

  /** Continue a turn that ran out of steps: replay the conversation with a
   * "Continue." nudge so the model picks up where it left off. */
  continueTurn = async (workspaceSlug: string, turnId: string) => {
    if (this.isStreaming || this.isApplyingDecision) return;
    const turn = this.findTurn(turnId);
    if (!turn || turn.role !== "assistant" || !turn.budgetExhausted) return;

    runInAction(() => {
      turn.budgetExhausted = false;
      turn.state = "streaming";
      turn.steps = [];
      turn.startedAt = Date.now();
    });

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
  private resumeAfterDecision = async (workspaceSlug: string, turn: TCopilotTurn) => {
    if (this.isApplyingDecision) return; // One continuation at a time across the panel.
    this.isApplyingDecision = true;
    this.pushStep(turn, clientStep(this.stepText, "applying_decision"));

    const history = this.history();
    const read_memory = this.readMemory();

    // The server owns execution: re-sending an already-applied proposal replays
    // its stored result instead of running it twice, so the client sends the
    // user's ruling for every card and never has to remember what already ran.
    const outcomes: TAICopilotDecisionOutcome[] = turn.actions.map((a) => {
      if (a.status === "pending" || a.status === "approved" || a.status === "failed") {
        return { id: a.id, approved: true, arguments: a.arguments };
      }
      if (a.status === "rejected") return { id: a.id, rejected: true, note: a.note };
      if (a.status === "expired") return { id: a.id, expired: true };
      return { id: a.id, skipped: true };
    });

    // A grouped plan carries its plan id so the server runs the steps in order
    // and stops at the first failure, instead of treating them as loose cards.
    const decision: TAICopilotDecision = { outcomes };
    if (turn.planId) decision.plan_id = turn.planId;

    const controller = new AbortController();
    this.abortController = controller;
    this.isStreaming = true;

    try {
      await copilotService.resumeCopilotTurn(
        workspaceSlug,
        {
          messages: history,
          read_memory,
          imported_visuals: this.visualHistory(),
          provider_id: this.chatProviderId,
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
          decision,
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
        if (!current) return;
        // A "pending" card whose decision never reached execution is un-decided
        // again: the server replays an already-applied proposal, so re-approving
        // is safe and the card must not sit forever in the applying state.
        if (current) {
          for (const card of current.actions) {
            if (card.status === "pending") card.status = "waiting";
          }
        }
        if (!aborted) {
          current.state = "error";
          current.error = this.errorMessage(caught, "The copilot could not continue.");
        }
      });
    } finally {
      runInAction(() => {
        this.isApplyingDecision = false;
        this.isStreaming = false;
        this.abortController = null;
        // A continuation that settles while minimised raises the launcher badge.
        if (this.minimised) this._finishedWhileMinimised = true;
      });
      this.persist(workspaceSlug);
      this.refreshPages(workspaceSlug);
    }
  };

  /** One turn is settled once every card in it has a terminal status. */
  private trySettleTurn = (workspaceSlug: string, turn: TCopilotTurn) => {
    // A card the user has decided but the server has not yet applied is
    // "pending"; only an undecided "waiting" card blocks the continuation.
    const stillWaiting = turn.actions.some((a) => a.status === "waiting");
    if (stillWaiting || this.isApplyingDecision) return;
    void this.resumeAfterDecision(workspaceSlug, turn);
  };

  approve = async (workspaceSlug: string, actionId: string, argumentsOverride?: Record<string, unknown>) => {
    // A decision is already being applied: never start a second resume, which
    // would re-send the same approved outcomes. The status check below also
    // guards the same card, but this covers a click on a different card while a
    // batch is still settling.
    if (this.isApplyingDecision) return;
    const pendingAction = this.findAction(actionId);
    if (!pendingAction || pendingAction.status !== "waiting") return;

    const turn = this.turns.find((t) => t.actions.some((a) => a.id === actionId));
    if (!turn) return;

    // The card may have edited the proposal (e.g. the sub-items/separate choice
    // or item titles); those edits ride along as the final arguments.
    if (argumentsOverride) pendingAction.arguments = argumentsOverride;

    // The card is "pending" (decided, not yet applied) rather than optimistically
    // "approved": the server reports the real outcome via the card_status event,
    // and a reload reads the proposal's true status, never a client guess.
    pendingAction.status = "pending";
    this.persist(workspaceSlug);

    // The outcome rides along in the single resume request; nothing executes
    // until the whole turn is settled and the server runs the approved subset.
    this.trySettleTurn(workspaceSlug, turn);
  };

  reject = async (workspaceSlug: string, actionId: string, note?: string) => {
    if (this.isApplyingDecision) return;
    const pendingAction = this.findAction(actionId);
    if (!pendingAction || pendingAction.status !== "waiting") return;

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
    if (this.isApplyingDecision) return;
    const pendingAction = this.findAction(actionId);
    if (!pendingAction || pendingAction.status !== "waiting") return;

    const turn = this.turns.find((t) => t.actions.some((a) => a.id === actionId));
    if (!turn) return;

    pendingAction.status = "skipped";
    this.persist(workspaceSlug);

    this.trySettleTurn(workspaceSlug, turn);
  };

  repropose = async (workspaceSlug: string, actionId: string) => {
    const expiredAction = this.findAction(actionId);
    if (!expiredAction || expiredAction.status !== "expired") return;

    // Re-proposing mints a brand-new server proposal: the write intent is the
    // same, but a fresh id and expiry window mean an already-applied proposal
    // can never be re-sent under its old id and double-applied.
    try {
      const fresh = await copilotService.reproposeProposal(workspaceSlug, actionId);
      runInAction(() => {
        expiredAction.id = fresh.id;
        expiredAction.proposed_at = fresh.proposed_at;
        expiredAction.expires_at = fresh.expires_at;
        expiredAction.editable_fields = fresh.editable_fields;
        expiredAction.status = "waiting";
        expiredAction.error = undefined;
        expiredAction.result = undefined;
        expiredAction.applied = false;
      });
      this.persist(workspaceSlug);
    } catch {
      // Leave the expired card as-is; the user can retry.
    }
  };

  /** Undo an applied change; the server confirms — or reports a conflict. */
  undo = async (workspaceSlug: string, actionId: string, force = false) => {
    const resolvedAction = this.findAction(actionId);
    if (!resolvedAction || resolvedAction.status !== "approved" || !resolvedAction.applied) return;

    try {
      const result = await copilotService.undoProposal(workspaceSlug, actionId, force ? "force" : undefined);
      runInAction(() => {
        resolvedAction.undone = true;
        resolvedAction.result = undefined;
      });
      setToast({ type: "success", title: "Change undone", message: result.summary });
      this.persist(workspaceSlug);
      this.refreshPages(workspaceSlug);
    } catch (caught) {
      // A conflict: surface the fields; the caller may re-issue with ``force``.
      const payload = caught as { code?: string; changed_fields?: string[]; error?: string };
      if (payload?.code === "conflict") {
        setToast({
          type: "warning",
          title: "Edited since the copilot's change",
          message: payload.error ?? "Undo only the untouched fields, or undo anyway.",
        });
      } else {
        setToast({ type: "error", title: "Could not undo", message: payload?.error ?? "Try again." });
      }
    }
  };

  /** Re-run an undone change, so it is applied again (and undoable again). */
  redo = async (workspaceSlug: string, actionId: string) => {
    const resolvedAction = this.findAction(actionId);
    if (!resolvedAction || !resolvedAction.undone) return;

    try {
      const result = await copilotService.redoProposal(workspaceSlug, actionId);
      runInAction(() => {
        resolvedAction.undone = false;
        resolvedAction.result = result.result;
      });
      setToast({ type: "success", title: "Change reapplied" });
      this.persist(workspaceSlug);
      this.refreshPages(workspaceSlug);
    } catch (caught) {
      const payload = caught as { error?: string };
      setToast({ type: "error", title: "Could not redo", message: payload?.error ?? "Try again." });
    }
  };

  /**
   * Rate an assistant message up or down. Optimistic: the thumb flips at once,
   * the server records (or clears, when the same rating is sent again) the row,
   * and a failure simply reverts the optimistic value. The message identity is
   * the turn's stable id, which the transcript snapshot round-trips.
   */
  rateMessage = async (workspaceSlug: string, turnId: string, rating: "up" | "down") => {
    const turn = this.findTurn(turnId);
    if (!turn || turn.role !== "assistant" || turn.state !== "complete") return;

    const current = turn.feedback?.rating;
    // The server treats a repeat of the same rating as a clear.
    const next = current === rating ? undefined : { rating };
    runInAction(() => {
      turn.feedback = next;
    });
    try {
      const saved = await copilotService.submitCopilotFeedback(workspaceSlug, {
        message_id: turn.id,
        rating,
        session_id: this.sessionId ?? undefined,
      });
      runInAction(() => {
        turn.feedback = saved.rating ? { rating: saved.rating } : undefined;
      });
    } catch {
      // Revert to what the user had before the optimistic flip.
      runInAction(() => {
        turn.feedback = current ? { rating: current } : undefined;
      });
    }
  };

  /**
   * Re-run a finished assistant answer in place, with the same context. The
   * turn is cleared back to streaming and the conversation replayed as it stood
   * *before* this answer was sent, so a Regenerate never feeds the previous
   * answer back to the model as if it were history.
   */
  regenerate = async (workspaceSlug: string, turnId: string) => {
    if (this.isStreaming || this.isApplyingDecision) return;
    const turn = this.findTurn(turnId);
    if (!turn || turn.role !== "assistant" || turn.state !== "complete") return;

    const userTurn = this.precedingUserTurn(turnId);
    if (!userTurn) return;

    runInAction(() => {
      turn.state = "streaming";
      turn.error = undefined;
      turn.content = "";
      turn.actions = [];
      turn.toolResults = [];
      turn.steps = [];
      turn.feedback = undefined;
      turn.followUps = undefined;
      turn.startedAt = Date.now();
    });
    this.lastContext = readContext(workspaceSlug) ?? this.lastContext;

    const read_memory = this.readMemory();
    await this.streamAssistantTurn(workspaceSlug, turn, this.historyUpTo(userTurn), read_memory, this.lastContext);
  };

  /**
   * Edit a user message and resend it. The edited message and everything after
   * it are dropped, then the turn reruns with the same context the edit now
   * carries: the panel asks for confirmation before calling this, so the
   * truncation is never silent.
   */
  editAndResend = async (workspaceSlug: string, turnId: string, content: string) => {
    if (this.isStreaming || this.isApplyingDecision) return;
    const message = content.trim();
    if (!message) return;
    const userTurn = this.findTurn(turnId);
    if (!userTurn || userTurn.role !== "user") return;

    const index = this.turns.findIndex((turn) => turn.id === turnId);
    if (index < 0) return;

    // The model must see the edited text, not the message it replaces: the
    // conversation before the edited turn, then the edited message itself.
    const history: TAICopilotMessage[] = this.historyUpTo(userTurn);
    history.push({ role: "user", content: message });

    const assistantTurn: TCopilotTurn = {
      id: nextTurnId("assistant"),
      role: "assistant",
      content: "",
      state: "streaming",
      actions: [],
      toolResults: [],
      steps: [],
      parts: [],
      startedAt: Date.now(),
    };

    runInAction(() => {
      // The edit rewrites history: the tail after it is gone by design.
      userTurn.content = message;
      this.turns = [...this.turns.slice(0, index), userTurn, assistantTurn];
    });
    this.persist(workspaceSlug);

    const read_memory = this.readMemory();
    await this.streamAssistantTurn(workspaceSlug, assistantTurn, history, read_memory, this.lastContext);
  };

  /**
   * Flip any undecided card past its server expiry window to ``expired``. Runs
   * on a timer and on session load, so a card that outlived its window while
   * the panel was closed shows expired the moment it is seen. The server enforces
   * the same deadline on resume; this timer only updates the card's look.
   */
  expireOverdueCards = (workspaceSlug: string) => {
    const now = Date.now();
    let changed = false;
    runInAction(() => {
      for (const turn of this.turns) {
        for (const card of turn.actions) {
          if (card.status !== "waiting") continue;
          const deadline = card.expires_at
            ? Date.parse(card.expires_at)
            : card.proposed_at
              ? Date.parse(card.proposed_at) + CARD_EXPIRY_MS
              : Number.NaN;
          if (Number.isNaN(deadline) || now < deadline) continue;
          card.status = "expired";
          changed = true;
        }
      }
    });
    if (changed) this.persist(workspaceSlug);
  };

  private persistable = (): (TAICopilotMessage & {
    id?: string;
    error?: string;
    cards?: unknown[];
    tool_results?: unknown[];
    trace_id?: string;
    model?: string;
    provider_id?: string;
  })[] =>
    this.turns.map((turn) => ({
      id: turn.id,
      role: turn.role,
      content: turn.content,
      error: turn.error,
      trace_id: turn.traceId,
      // The model/provider the turn ran on, round-tripped so the snapshot save
      // keeps the "Switched to <model>" line.
      model: turn.model,
      provider_id: turn.providerId,
      cards: turn.actions.map((a) => ({
        id: a.id,
        tool: a.tool,
        arguments: a.arguments,
        description: a.description,
        status: a.status,
        proposed_at: a.proposed_at,
        expires_at: a.expires_at,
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
    this.sessionAttachments = session.attachments ?? [];
    this.sessionDocuments = session.documents ?? [];
    this.summaryMessageCount = session.summary_message_count ?? 0;
    this.turns = session.messages.map((message, index) => ({
      // A message the server knows keeps its own stable id (round-tripped through
      // the snapshot); one loaded fresh falls back to a positional id.
      id: typeof message.id === "string" && message.id ? message.id : `loaded-${index}-${message.role}`,
      role: message.role,
      content: message.content,
      // A persisted failure reloads as an errored turn so its Retry action
      // is still available instead of silently vanishing.
      state: (message.error ? "error" : "complete") as TCopilotMessageState,
      error: typeof message.error === "string" ? message.error : undefined,
      traceId: typeof message.trace_id === "string" ? message.trace_id : undefined,
      feedback: message.feedback,
      // The server-stamped timing; ``startedAt`` stays the client wall-clock used
      // live, but a reload draws "Worked for Ns" from the stored duration so it
      // reads the same as when the turn finished.
      startedAt: typeof message.started_at === "string" ? Math.round(Date.parse(message.started_at)) : undefined,
      finishedAt: typeof message.finished_at === "string" ? Math.round(Date.parse(message.finished_at)) : undefined,
      durationSeconds: typeof message.duration_seconds === "number" ? message.duration_seconds : undefined,
      // Which fences are drawn as visuals: the server's record, so a reload draws
      // exactly what the stream did.
      visuals: Array.isArray(message.visuals) ? message.visuals : undefined,
      actions: (message.cards ?? []).map((card) => {
        const c = card as Record<string, unknown>;
        return {
          id: String(c.id ?? ""),
          tool: String(c.tool ?? ""),
          arguments: (c.arguments as Record<string, unknown>) ?? {},
          description: String(c.description ?? ""),
          status: (c.status as TAICopilotCardStatus) ?? "waiting",
          proposed_at: typeof c.proposed_at === "string" ? c.proposed_at : undefined,
          expires_at: typeof c.expires_at === "string" ? c.expires_at : undefined,
          error: typeof c.error === "string" ? c.error : undefined,
          result: c.result as Record<string, unknown> | undefined,
          applied: c.applied === true,
          undoable: c.undoable === true,
          undone: c.undone === true,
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
      // The turn's thinking, kept with the message: a reload shows the same
      // thought-then-steps timeline, collapsed, without re-asking the model.
      parts: thinkingParts(message),
      // The model (and provider) this turn ran on, so a reload draws the
      // "Switched to <model>" divider where the model changed.
      model: typeof message.model === "string" ? message.model : undefined,
      providerId: typeof message.provider_id === "string" ? message.provider_id : undefined,
    }));
    // The conversation's model override is the last assistant turn's provider:
    // a reload keeps the choice the user made, and a new chat (no turns) starts
    // back on the default.
    let lastAssistant: TCopilotTurn | undefined;
    for (let i = this.turns.length - 1; i >= 0; i--) {
      if (this.turns[i].role === "assistant") {
        lastAssistant = this.turns[i];
        break;
      }
    }
    this.chatProviderId = lastAssistant?.providerId ?? null;
  };

  /**
   * Run one session switch (load, new chat, or open a past chat). ``send``
   * awaits the in-flight switch so a message typed while it is pending is sent
   * with that chat's history and saved after it. Only the newest switch may
   * write its payload: a slower, superseded request never overwrites the chat
   * the user switched to afterwards.
   */
  private runSessionSwitch = (task: (token: number) => Promise<void>): Promise<void> => {
    const token = ++this.switchToken;
    this.isLoadingSession = true;
    // Wrap the task so the loading flag is cleared in the same settlement the
    // caller awaits (a `.finally` on the side would run a microtask later).
    const promise = task(token).finally(() => {
      if (this.loadPromise === promise) this.loadPromise = null;
      // The newest switch owns the loading flag: whichever way it settled
      // (success, failure, or an empty chat), the skeleton must never stay up.
      // A superseded switch leaves the flag to the newer one.
      if (this.isCurrentSwitch(token)) runInAction(() => (this.isLoadingSession = false));
    });
    this.loadPromise = promise;
    return promise;
  };

  /**
   * A switch (openSession/newChat) failed after it had superseded an in-flight
   * load: that load's chat was thrown away and the panel is now empty with no
   * session. Load the workspace's current chat again so it is not left blank.
   * Only for the newest failed switch, and only once (a failed reload stays a
   * failed reload, showing its error).
   */
  private reloadAfterFailedSwitch = (token: number, workspaceSlug: string) => {
    if (!this.isCurrentSwitch(token)) return;
    if (this.sessionId || this.turns.length > 0) return;
    // Deferred a microtask: the failed switch's own settlement (clearing the
    // loading flag) runs first, then this reload owns the flag.
    void Promise.resolve().then(() => {
      if (this.sessionId || this.turns.length > 0) return undefined;
      void this.loadSession(workspaceSlug);
      return undefined;
    });
  };

  /** True when ``token`` is still the newest switch request. */
  private isCurrentSwitch = (token: number): boolean => token === this.switchToken;

  loadSession = (workspaceSlug: string): Promise<void> =>
    this.runSessionSwitch((token) => this.performLoadSession(workspaceSlug, token));

  private performLoadSession = async (workspaceSlug: string, token: number) => {
    this.workspaceSlug = workspaceSlug;
    this.turns = [];
    this.sessionLoadError = null;
    try {
      const session = await copilotService.getCopilotSession(workspaceSlug);
      if (!this.isCurrentSwitch(token)) return;
      runInAction(() => {
        this.applySessionPayload(session);
        // Restore the last sent context so Retry keeps its screen after a reload.
        this.lastContext = readContext(workspaceSlug);
      });
    } catch (caught) {
      // A failed load must not block the chat; it starts empty but says so,
      // instead of silently pretending the conversation was simply blank. A
      // superseded load must not wipe the chat a newer switch already opened.
      if (!this.isCurrentSwitch(token)) return;
      runInAction(() => {
        this.sessionId = null;
        this.sessionVersion = 0;
        this.turns = [];
        this.sessionLoadError = this.errorMessage(caught, "The copilot could not load this conversation.");
      });
    } finally {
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
      .map(({ id, role, content, error, cards, tool_results, trace_id, model, provider_id }) => ({
        id,
        role,
        content,
        error,
        cards,
        tool_results,
        trace_id,
        model,
        provider_id,
      }));
    // Deep-copy the snapshot so a queued save writes exactly what was current
    // when it was requested, not whatever the card objects point to later.
    const snapshot = JSON.parse(JSON.stringify(messages)) as TAICopilotSessionMessage[];
    this.persistQueue = this.persistQueue.then(() => this.saveSnapshot(workspaceSlug, snapshot)).catch(() => {});
  };

  /** One queued snapshot save, carrying the version current when it runs. */
  private saveSnapshot = async (workspaceSlug: string, snapshot: TAICopilotSessionMessage[]) => {
    // The live store's version, read now — not the one this (possibly replaced)
    // instance held when the snapshot was queued.
    const live = this.root?.copilot ?? this;
    const version = live.sessionVersion;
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
    return this.runSessionSwitch(async (token) => {
      try {
        // Start a fresh chat: the server archives the active one non-destructively.
        const session = await copilotService.createCopilotSession(workspaceSlug);
        // A newer switch landed meanwhile: its chat is the one on screen.
        if (!this.isCurrentSwitch(token)) return;
        runInAction(() => {
          this.applySessionPayload(session);
          this.isStreaming = false;
          this.isApplyingDecision = false;
          // A fresh chat has no last turn to retry against.
          this.lastContext = undefined;
          writeContext(workspaceSlug, undefined);
        });
      } catch {
        // A newer switch landed meanwhile: its chat is the one on screen, so a
        // late failure here must not clear it (nor that newer switch's state).
        if (!this.isCurrentSwitch(token)) return;
        // Even if starting fails, the input clears; the next save lazily creates
        // an active session.
        runInAction(() => {
          this.sessionId = null;
          this.sessionVersion = 0;
          this.turns = [];
          this.isStreaming = false;
          this.isApplyingDecision = false;
        });
        // A load this newChat superseded had already cleared the panel: bring
        // the workspace's current chat back instead of leaving it empty.
        this.reloadAfterFailedSwitch(token, workspaceSlug);
      }
    });
  };

  /** How many chats one page of history holds. */
  static readonly HISTORY_PAGE_SIZE = 20;
  /**
   * The search the newest history request was made with. A slower, older
   * request (a previous search, or the first page of a term the user has since
   * replaced) must not overwrite the list the user is looking at now.
   */
  private historyRequest: string | null = null;

  /**
   * Load the first page of the workspace's chat history: past chats plus the
   * active chat, newest activity first, pinned above the rest. ``search``
   * narrows to chats whose title or any message contains it; the server does
   * the matching, so it covers full transcripts the panel never loaded.
   */
  listHistory = async (workspaceSlug: string, search?: string) => {
    const term = (search ?? "").trim();
    const requestKey = `${workspaceSlug}::${term}`;
    this.historyRequest = requestKey;
    this.historySearch = term;
    this.isLoadingHistory = true;
    this.historyLoadError = null;
    try {
      const page = await copilotService.getCopilotSessions(workspaceSlug, {
        search: term || undefined,
        limit: CopilotStore.HISTORY_PAGE_SIZE,
        offset: 0,
      });
      if (this.historyRequest !== requestKey) return;
      runInAction(() => {
        this.sessions = page.sessions;
        this.historyTotal = page.total;
        this.historyHasMore = page.hasMore;
      });
    } catch (caught) {
      if (this.historyRequest !== requestKey) return;
      runInAction(() => {
        this.sessions = [];
        this.historyTotal = 0;
        this.historyHasMore = false;
        this.historyLoadError = this.errorMessage(caught, "The copilot could not load past chats.");
      });
    } finally {
      if (this.historyRequest === requestKey) {
        runInAction(() => {
          this.isLoadingHistory = false;
        });
      }
    }
  };

  /** Load the next page of history and append it (the history list's infinite scroll). */
  loadMoreHistory = async (workspaceSlug: string) => {
    if (this.isLoadingHistory || this.isLoadingMoreHistory || !this.historyHasMore) return;
    const term = this.historySearch;
    const requestKey = `${workspaceSlug}::${term}`;
    const offset = this.sessions.length;
    this.isLoadingMoreHistory = true;
    try {
      const page = await copilotService.getCopilotSessions(workspaceSlug, {
        search: term || undefined,
        limit: CopilotStore.HISTORY_PAGE_SIZE,
        offset,
      });
      // The search changed under this request: its rows no longer belong.
      if (this.historyRequest !== requestKey) return;
      runInAction(() => {
        // De-duplicate on id: a chat that moved (a new message, a pin) between
        // pages could otherwise arrive twice.
        const known = new Set(this.sessions.map((session) => session.id));
        this.sessions = [...this.sessions, ...page.sessions.filter((session) => !known.has(session.id))];
        this.historyTotal = page.total;
        this.historyHasMore = page.hasMore;
      });
    } catch (caught) {
      if (this.historyRequest !== requestKey) return;
      runInAction(() => {
        this.historyLoadError = this.errorMessage(caught, "The copilot could not load past chats.");
      });
    } finally {
      runInAction(() => {
        this.isLoadingMoreHistory = false;
      });
    }
  };

  /** Reopen a past chat: it becomes the active session (the current one is archived). */
  openSession = async (workspaceSlug: string, sessionId: string) => {
    this.abortController?.abort();
    return this.runSessionSwitch(async (token) => {
      try {
        const session = await copilotService.setCopilotSessionArchived(workspaceSlug, sessionId, false);
        // A newer switch landed meanwhile: its chat is the one on screen.
        if (!this.isCurrentSwitch(token)) return;
        runInAction(() => {
          this.applySessionPayload(session);
          this.isStreaming = false;
          this.isApplyingDecision = false;
        });
        // The previous active chat just moved into history.
        await this.listHistory(workspaceSlug);
      } catch {
        // A failed switch leaves the current chat untouched — unless a load it
        // superseded had already cleared the panel, in which case the workspace's
        // current chat is loaded again so the panel is not left empty.
        this.reloadAfterFailedSwitch(token, workspaceSlug);
      }
    });
  };

  /**
   * Rename a chat. The list updates immediately (the optimistic title) and
   * takes the server's answer, which is authoritative: an empty title comes
   * back as the automatic one rather than the panel inventing a fallback.
   */
  renameSession = async (workspaceSlug: string, sessionId: string, title: string) => {
    const previous = this.sessions.find((session) => session.id === sessionId);
    if (!previous) return;
    runInAction(() => {
      this.sessions = this.sessions.map((session) => (session.id === sessionId ? { ...session, title } : session));
    });
    try {
      const saved = await copilotService.renameCopilotSession(workspaceSlug, sessionId, title);
      runInAction(() => {
        this.sessions = this.sessions.map((session) =>
          session.id === sessionId ? { ...session, title: saved.title } : session
        );
      });
    } catch {
      // Keep the old title rather than a rename that never reached the server.
      runInAction(() => {
        this.sessions = this.sessions.map((session) => (session.id === sessionId ? previous : session));
      });
    }
  };

  /**
   * Pin (or unpin) a chat. Pinned chats sort above the rest, so the list is
   * re-sorted locally and then re-read from the server to get the same order
   * paging will use.
   */
  setSessionPinned = async (workspaceSlug: string, sessionId: string, isPinned: boolean) => {
    const previous = this.sessions.find((session) => session.id === sessionId);
    if (!previous) return;
    runInAction(() => {
      this.sessions = sortSessions(
        this.sessions.map((session) => (session.id === sessionId ? { ...session, is_pinned: isPinned } : session))
      );
    });
    try {
      await copilotService.setCopilotSessionPinned(workspaceSlug, sessionId, isPinned);
      await this.listHistory(workspaceSlug, this.historySearch);
    } catch {
      runInAction(() => {
        this.sessions = this.sessions.map((session) => (session.id === sessionId ? previous : session));
      });
    }
  };

  /**
   * Delete a chat for good. Deleting the open chat leaves the panel with no
   * session, so it starts an empty chat on the next save instead of pointing at
   * rows that are gone.
   */
  deleteSession = async (workspaceSlug: string, sessionId: string) => {
    const previous = this.sessions;
    const previousTotal = this.historyTotal;
    const wasOpen = this.sessionId === sessionId;
    runInAction(() => {
      this.sessions = this.sessions.filter((session) => session.id !== sessionId);
      this.historyTotal = Math.max(0, this.historyTotal - 1);
      if (this.sessionId === sessionId) {
        this.sessionId = null;
        this.sessionVersion = 0;
        this.turns = [];
        this.sessionAttachments = [];
        this.sessionDocuments = [];
        this.summaryMessageCount = 0;
      }
    });
    try {
      await copilotService.deleteCopilotSession(workspaceSlug, sessionId);
    } catch {
      // The chat is still there: put the list back rather than hide it (and
      // re-read the open chat if it was the one being deleted).
      runInAction(() => {
        this.sessions = previous;
        this.historyTotal = previousTotal;
      });
      if (wasOpen) await this.loadSession(workspaceSlug);
      return;
    }
    // Re-read the first page so the list fills back up and paging stays aligned.
    await this.listHistory(workspaceSlug, this.historySearch);
  };
}
