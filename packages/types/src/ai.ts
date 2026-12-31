/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { TCopilotChart } from "./charts/copilot";
import type { IProjectLite } from "./project";
import type { IWorkspaceLite } from "./workspace";

export interface IGptResponse {
  response: string;
  response_html: string;
  count: number;
  project_detail: IProjectLite;
  workspace_detail: IWorkspaceLite;
}

// ---------------------------------------------------------------------------
// Copilot
// ---------------------------------------------------------------------------

export type TAIProviderKind = "openai-compatible" | "openrouter" | "local";

/**
 * Tasks a provider can be pinned to. Mirrors AI_TASK_KEYS on the API.
 * `agents` covers every proactive background run (digests, stale work, rules);
 * a task with nothing pinned to it uses the default provider.
 */
export type TAIProviderTask = "chat" | "description" | "sections" | "agents" | "suggestions";

export type TAIProvider = {
  id: string;
  label: string;
  kind: TAIProviderKind;
  base_url: string;
  model: string;
  task_overrides: TAIProviderTask[];
  is_default: boolean;
  has_key: boolean;
  /** The effective context window in tokens (configured, or auto-detected). */
  context_size?: number;
  /** What the model supports, derived from its name. */
  capabilities?: {
    supports_tools: boolean;
    supports_images: boolean;
    supports_reasoning: boolean;
  };
  /** Only present when a health check was requested on the detail endpoint. */
  endpoint_reachable?: boolean | null;
  created_at: string;
  updated_at: string;
};

/** Write payload; `api_key` is omitted on update to keep the stored key. */
export type TAIProviderInput = {
  label: string;
  kind: TAIProviderKind;
  base_url: string;
  model: string;
  task_overrides?: TAIProviderTask[];
  is_default?: boolean;
  api_key?: string;
};

/** Result of listing a provider endpoint's models. */
export type TAIModelDiscovery = {
  models: string[];
  /** Present when the endpoint could not be queried; the form then allows manual entry. */
  error: string | null;
};

/** Result of a real completion against a provider. */
export type TAIProviderTestResult = {
  ok: boolean;
  error: string | null;
  latency_ms: number | null;
  message: string | null;
};

// ---------------------------------------------------------------------------
// Project document templates
// ---------------------------------------------------------------------------

export type TProjectTemplateKind = "task" | "page";

export type TProjectTemplateSection = {
  id?: string;
  key?: string;
  heading: string;
  prompt: string;
  placeholder?: string;
  blocks?: unknown[];
  source?: "generated" | "collected";
  collector?: string;
  coverage?: string[];
  /** Structured rules whose violations become flags for people to judge. */
  rules?: {
    id?: string;
    kind: string;
    from?: string;
    field?: string;
    to?: string;
    target_field?: string;
    link_field?: string;
    kind_field?: string;
    kind_value?: string;
    label?: string;
  }[];
  order?: number;
};

export type TProjectTemplate = {
  id: string;
  name: string;
  icon: string;
  kind: TProjectTemplateKind;
  is_default: boolean;
  sort_order: number;
  /** Short summary shown in the template picker. */
  description?: string;
  /** Instructions sent with every section of this template. */
  rules?: string;
  created_at: string;
  updated_at: string;
  sections: TProjectTemplateSection[];
};

export type TProjectTemplateInput = {
  name: string;
  icon?: string;
  kind: TProjectTemplateKind;
  is_default?: boolean;
  description?: string;
  rules?: string;
  sections: TProjectTemplateSection[];
};

/** A named section of a project's document template. */
export type TAISectionTemplate = {
  key: string;
  name: string;
  prompt: string;
  order: number;
  target: "task" | "module" | "page";
  enabled: boolean;
};

export type TProjectAISettings = {
  sections: TAISectionTemplate[];
};

/** One generated section, as returned by the generation endpoint. */
export type TAIGeneratedSection = {
  key: string;
  name: string;
  markdown: string;
  html?: string;
  json?: Record<string, unknown> | null;
  error?: string;
};

export type TAISectionGenerationResult = {
  sections: TAIGeneratedSection[];
  source_truncated: boolean;
};

export type TAICopilotRole = "user" | "assistant";

export type TAICopilotMessage = {
  role: TAICopilotRole;
  content: string;
};

/**
 * A visual the conversation shows: a Mermaid diagram, a chart spec or an HTML
 * document. It is the same content `insert_visual` accepts, so showing one costs
 * nothing and placing it is the approved write.
 */
export type TCopilotVisual =
  | { kind: "mermaid"; diagram: string; caption?: string; title?: string }
  | { kind: "chart"; chart: TCopilotChart; caption?: string }
  | { kind: "html"; html: string; caption?: string; title?: string };

/** A file the user dropped into the Copilot chat, as returned by the upload endpoint. */
export type TCopilotAttachment = {
  attachment_id: string;
  name: string;
  type: string;
  size: number;
  characters: number;
  truncated_on_extract: boolean;
};

/** A chat attachment as stored on the session: id, name, type and size. */
export type TCopilotSessionAttachment = {
  id: string;
  name: string;
  type: string;
  size: number;
  /** Extracted character count, present for text attachments (e.g. a pasted text). */
  characters?: number;
};

/** A large text stored as a navigable side document for the conversation. */
export type TCopilotDocument = {
  id: string;
  name: string;
  size: number;
  characters: number;
  outline: { id: string; name: string; size: number }[];
};

export type TAICopilotFeedbackRating = "up" | "down";

/** One rating in the workspace admins' feedback list, with the trace link. */
export type TAICopilotFeedback = {
  id: string;
  message_id: string;
  rating: TAICopilotFeedbackRating;
  note: string;
  trace_id: string;
  sequence: number;
  message_preview: string;
  session_id: string | null;
  created_at: string;
  user: { id: string; email: string; display_name: string };
};

/** The workspace admins' feedback list payload. */
export type TAICopilotFeedbackList = { feedback: TAICopilotFeedback[] };

/** A thumbs rating on one assistant message, as the panel restores on reload. */
export type TAICopilotMessageFeedback = {
  rating: TAICopilotFeedbackRating;
  note?: string;
};

/** A persisted message, with the render-only fields the session store keeps off the transcript. */
export type TAICopilotSessionMessage = TAICopilotMessage & {
  id?: string;
  error?: string;
  cards?: unknown[];
  tool_results?: unknown[];
  trace_id?: string;
  /** The model this assistant turn ran on, so a reload draws the "Switched to" line. */
  model?: string;
  /** The provider id this assistant turn ran on (the chat's model override). */
  provider_id?: string;
  /** The turn's thinking timeline, display-only, collapsed on reload. */
  thinking?: unknown[];
  /** The server-stamped timing, so a reload shows the same "Worked for Ns". */
  started_at?: string;
  finished_at?: string;
  duration_seconds?: number;
  feedback?: TAICopilotMessageFeedback;
  /**
   * The fenced visuals an assistant answer shows (`{kind, index, caption?}`), in
   * fence order. Derived from the content, so a reload draws the same diagram.
   */
  visuals?: TCopilotVisualFence[];
};

/**
 * Which fenced code blocks in an answer are drawn as visuals. `index` counts
 * fenced blocks from zero, in the order they appear.
 */
export type TCopilotVisualFence = { kind: "mermaid" | "html"; index: number; caption?: string };

/** The serialised shape of one copilot conversation from the session endpoints. */
export type TAICopilotSessionPayload = {
  session_id: string | null;
  title: string;
  version: number;
  is_archived: boolean;
  is_pinned?: boolean;
  /** How many earliest messages the server folded into the running summary. */
  summary_message_count?: number;
  messages: TAICopilotSessionMessage[];
  attachments: TCopilotSessionAttachment[];
  documents?: TCopilotDocument[];
};

/** One entry in the chat history list. */
export type TAICopilotSessionSummary = {
  id: string;
  title: string;
  is_archived: boolean;
  /** Pinned chats sort above the rest of the history. */
  is_pinned: boolean;
  version: number;
  updated_at: string;
  message_count: number;
  preview: string;
};

/** One page of the chat history list. */
export type TAICopilotSessionsPage = {
  sessions: TAICopilotSessionSummary[];
  /** How many chats match (after any search), across every page. */
  total: number;
  /** True when another page follows the one returned. */
  hasMore: boolean;
};

/** A write the copilot wants to perform, pending user approval. */
export type TAICopilotAction = {
  /** The server proposal id — the idempotency key the resume endpoint locks on. */
  id: string;
  tool: string;
  arguments: Record<string, unknown>;
  description: string;
  /** When the proposal was made (ISO timestamp); drives the card's expiry countdown. */
  proposed_at?: string;
  /** When the proposal expires server-side (ISO timestamp); the server refuses approval past this. */
  expires_at?: string;
  /** The card-editable argument keys, from the server's proposal snapshot. */
  editable_fields?: string[];
  /** A readable before/after preview computed server-side for update proposals,
   * so the card shows names (state, assignees, labels, …) not UUIDs. */
  preview_diff?: TCopilotPreviewDiff;
};

/** One before/after change on a single field, resolved to human-readable names. */
export type TCopilotDiffField = {
  field: string;
  before: string;
  after: string;
  /** True when the field is prose (the description) rendered as a word diff. */
  is_text?: boolean;
};

/**
 * The dry run a proactive-agent proposal carries: how often the rule would have
 * fired in the recent past, computed from its trigger before it exists. A
 * schedule is counted from its cron; an event rule from the events that happened.
 * ``known`` is false when the trigger could not be read, and the card then shows
 * ``summary`` alone rather than a fabricated zero.
 */
export type TCopilotRulePreview = {
  source: "schedule" | "event";
  count: number;
  known: boolean;
  window_days?: number;
  /** The plain sentence the card shows ("This would have fired 4 times …"). */
  summary: string;
  /** Per-event counts, for an event rule. */
  per_event?: Array<{ event: string; label: string; count: number }>;
};

/** A server-computed readable preview of an ``update_work_item(s)`` proposal. */
export type TCopilotPreviewDiff = {
  tool:
    | "update_work_item"
    | "update_work_items"
    | "create_agent_rule"
    | "update_agent_rule"
    /** Project settings: name, identifier, timezone, estimate, switches, defaults. */
    | "update_project"
    /** A cross-project move: each item's old → new identifier and what is dropped. */
    | "move_work_items_to_project"
    /** One template applied to many documents: one before/after row per document. */
    | "apply_template_to_many"
    /** One existing document converted into its template, from its own text. */
    | "convert_to_template"
    /** Many documents converted into their template in one approval, per item. */
    | "convert_to_template_to_many"
    /** A description revert: the current body against the saved version's body. */
    | "restore_work_item_description";
  /** Per-item change rows; capped for bulk, with ``count`` carrying the total. */
  items: Array<{
    identifier: string;
    fields: TCopilotDiffField[];
    /** Present on a bulk conversion: what happened to this item on the card. */
    status?: "converted" | "converted_with_old_text" | "needs_rerun" | "empty" | "failed";
    /** Present on a bulk conversion: whether this item keeps its old text below one heading. */
    keeps_old_text?: boolean;
  }>;
  count: number;
  /** Present on a rule proposal: the dry run the card shows in plain words. */
  rule_preview?: TCopilotRulePreview;
  /** Present on a bulk template proposal: the template and the sections it writes. */
  template?: string;
  sections?: string[];
  /** Present on a bulk template proposal with ``fill``: where the sections come from. */
  filled_from?: string;
  /** Present on a conversion (``convert_to_template``): the three outcomes. */
  filled?: string[];
  partial?: Array<{ key: string; heading: string; missing: string[] }>;
  failed?: Array<{ key: string; heading: string; error: string }>;
  /** Sections written from the document's own headings, not the model. */
  kept_from_document?: string[];
  /** The open questions the conversion left, for a person to answer. */
  open_items?: Array<{ question: string; section?: string }>;
  /** Whether the old text is replaced, and — when not — the one heading it is kept under. */
  replaces_content?: boolean;
  keeps_old_text?: boolean;
  keeps_old_text_under?: string;
  /** Content Markdown cannot carry, kept below "Previous description". */
  preserved?: Array<{ kind: string; label: string }>;
  /** One sentence for the card: what was converted and what happens to the old text. */
  summary?: string;
};

/** One step of a grouped plan: a write with its own items and diff. */
export type TCopilotPlanStep = TAICopilotAction & {
  /** How many entities this step touches, for the plan's total. */
  item_count?: number;
};

/** A grouped job reviewed as one card: ordered steps plus a total. */
export type TCopilotPlan = {
  id: string;
  kind: "plan";
  steps: TCopilotPlanStep[];
  total: { items: number; steps: number };
  proposed_at: string;
  expires_at: string;
};

/** Lifecycle of an approval card. ``waiting`` is the canonical state on the panel; ``pending`` is the legacy alias. */
export type TAICopilotCardStatus = "waiting" | "approved" | "rejected" | "failed" | "expired" | "pending" | "skipped";

/** One block of a resume decision: the user's ruling for a single proposed write. */
export type TAICopilotDecisionOutcome =
  | { id: string; approved: true; arguments?: Record<string, unknown> }
  | { id: string; rejected: true; note?: string }
  | { id: string; skipped: true }
  | { id: string; expired: true };

/** The whole decision for a turn — one request settles every card at once. */
export type TAICopilotDecision = {
  outcomes: TAICopilotDecisionOutcome[];
  /** Present when the turn was grouped into a plan: the server runs the steps in order. */
  plan_id?: string;
};

/** Per-card execution result streamed by the resume endpoint before the model continuation. */
export type TAICopilotCardStatusEvent =
  | { type: "card_status"; id: string; status: "applied"; result: Record<string, unknown>; undoable?: boolean }
  | {
      type: "card_status";
      id: string;
      status: "failed";
      error: string;
      result?: Record<string, unknown>;
    };

/** The undo endpoint's success payload; a conflict or not-undoable refusal throws instead. */
export type TAICopilotUndoResult = {
  undone: boolean;
  summary?: string;
  applied?: number;
  error?: string;
};

/** A freshly re-proposed card, minted under a new server proposal id. */
export type TAICopilotProposalRepropose = {
  id: string;
  proposal_id: string;
  tool: string;
  arguments: Record<string, unknown>;
  description: string;
  proposed_at: string;
  expires_at: string;
  editable_fields: string[];
};

/** One row of the change-history screen: a copilot (or rule) change, undoable. */
export type TAICopilotChange = {
  id: string;
  tool: string;
  /** The human-readable "what changed" summary, resolved server-side. */
  description: string;
  /** Where the change came from: ``chat`` or ``rule``. */
  source: "chat" | "rule" | string;
  status: string;
  /** How many items the write touched, from its diff or arguments. */
  affected_count: number;
  /** The project the write acted on, when its arguments name one. */
  project_id: string | null;
  /** The readable before/after diff (card 23), when the write has one. */
  preview_diff: TCopilotPreviewDiff | null;
  /** The grouped plan the change was a step of, when reviewed as one job. */
  plan_id: string | null;
  /** The originating conversation, for "why did this happen". */
  session_id: string | null;
  message_id: string | null;
  created_at: string;
  decided_at: string | null;
  /** Set when the change was later undone; the row's undo/redo affordance. */
  undone_at: string | null;
  user: { id: string; email: string; display_name: string };
};

/** The change-history endpoint's paginated payload. */
export type TAICopilotChangeHistory = {
  changes: TAICopilotChange[];
  total: number;
  page: number;
  page_size: number;
  has_more: boolean;
};

/** Filters the change-history screen applies to the list. */
export type TAICopilotChangeHistoryFilters = {
  user?: string;
  project?: string;
  tool?: string;
  source?: "chat" | "rule";
  undone?: boolean;
  after?: string;
  before?: string;
  page?: number;
  page_size?: number;
};

/** Why an agent ran: an event batch or a schedule, and the run that fired it. */
export type TAICopilotSuggestionTrigger = {
  type: "event" | "schedule" | string;
  /** The plain sentence the run recorded, e.g. "work_item.created PR-1 Billing". */
  summary: string;
  events: { type?: string; summary?: string }[];
  cron?: string | null;
  timezone?: string | null;
  run_id: string;
  run_status: string;
  ran_at: string | null;
};

/**
 * One agent suggestion in the inbox: a proposal card with its provenance.
 * ``id`` is the server proposal id the decide endpoint locks on.
 */
export type TAICopilotSuggestion = {
  id: string;
  tool: string;
  arguments: Record<string, unknown>;
  edited_arguments: Record<string, unknown> | null;
  editable_fields: string[];
  status: string;
  /** The human-readable "what it will do" line, resolved server-side. */
  description: string;
  rule: { id: string; name: string; kind: string; enabled: boolean } | null;
  trigger: TAICopilotSuggestionTrigger | null;
  author: { id: string; email?: string; display_name?: string } | null;
  preview_diff: TCopilotPreviewDiff | null;
  affected_count: number;
  plan_id: string | null;
  created_at: string;
  expires_at: string;
  decided_at: string | null;
  /** This caller's own snooze, if they put the card away. */
  snoozed_until: string | null;
  /** Whether this caller may approve or reject it (the workspace policy). */
  can_decide: boolean;
};

/** What the inbox may offer a caller, so the UI never shows a dead control. */
export type TAICopilotSuggestionPermissions = {
  can_approve: boolean;
  approval_policy: "admins_only" | "admins_and_members" | string;
  is_admin: boolean;
};

/** The open-suggestion counts for the inbox badge. */
export type TAICopilotSuggestionCount = {
  total: number;
  /** How many of ``total`` this caller may approve (the rest need an admin). */
  actionable: number;
  can_approve: boolean;
};

/** The suggestion inbox's paginated payload. */
export type TAICopilotSuggestionInbox = {
  suggestions: TAICopilotSuggestion[];
  total: number;
  page: number;
  page_size: number;
  has_more: boolean;
  permissions: TAICopilotSuggestionPermissions;
  count: TAICopilotSuggestionCount;
};

/** One decision on a suggestion, as the server reports it. */
export type TAICopilotSuggestionDecision = {
  suggestion: TAICopilotSuggestion;
  decision?: { status: string; error?: string | null; undoable?: boolean };
  rule_paused?: boolean;
};

/**
 * What a selection suggestion is for.
 *
 * - `edit` rewrites the selection (reviewed as a before/after, never applied alone),
 * - `answer` opens the Copilot with the selection as context,
 * - `check` compares the selection with the rest of the document and flags what
 *   does not match, changing nothing,
 * - `do` proposes an action on an approval card.
 */
export type TSelectionSuggestionKind = "edit" | "answer" | "check" | "do";

/** One action the selection dropdown offers for the selected text. */
export type TSelectionSuggestion = {
  kind: TSelectionSuggestionKind;
  /** A short verb phrase (at most six words) saying what will happen. */
  label: string;
  /** How to carry it out: the instruction the model would follow. */
  instruction: string;
  /** For a `do` suggestion: the approval action it proposes. */
  action?: string;
  /** Chosen by rule, before any model call. */
  instant?: boolean;
};

/**
 * One event of the selection-suggestion stream.
 *
 * `instant` arrives first, with no model call. `suggestions` arrives as the list
 * is parsed (partial rows first, then the final list). `done` closes the stream;
 * `error` means the inferred list failed, and the instant rows stand.
 */
export type TSelectionSuggestionStreamEvent =
  | { type: "instant"; items: TSelectionSuggestion[] }
  | { type: "suggestions"; items: TSelectionSuggestion[]; partial: boolean; reason?: string | null }
  | { type: "done"; usage?: Record<string, number> | null; items?: TSelectionSuggestion[] }
  | { type: "error"; message: string; code?: string };

/**
 * One event of a background copilot turn's SSE stream.
 *
 * ``seq`` is the turn's sequence number — the Redis stream entry id the server
 * assigns as each event is written. The panel renders parts by it, so order
 * never regroups by type. ``internal`` marks a step the user should not see
 * (loading tools and other plumbing); the server sets it, the client hides it
 * from the timeline and keeps it for the admin debug view.
 */
export type TAICopilotStreamEvent = {
  seq?: string;
} & (
  | { type: "text_delta"; text: string }
  | { type: "reasoning_delta"; text: string }
  | { type: "reasoning_done"; seconds?: number }
  | {
      type: "step";
      text: string;
      call_id?: string;
      tool?: string;
      internal?: boolean;
      document_id?: string;
      section?: string;
    }
  | {
      type: "tool_result";
      tool: string;
      result: Record<string, unknown>;
      id: string;
      arguments: Record<string, unknown>;
    }
  | { type: "tool_call_proposed"; action: TAICopilotAction }
  | { type: "plan_proposed"; plan: TCopilotPlan }
  | { type: "budget_exhausted"; message?: string }
  | TAICopilotCardStatusEvent
  | { type: "error"; message: string }
  | { type: "stopped" }
  | {
      type: "done";
      proposed: TAICopilotAction[];
      stopped?: boolean;
      /** The model this turn ran on, so the live turn shows the switch line. */
      model?: string;
      /** The provider id this turn ran on (the chat's model override). */
      provider_id?: string | null;
    }
);

/** A read-tool lookup the copilot performed, surfaced for transparency. */
export type TAICopilotToolResult = {
  id: string;
  tool: string;
  result: Record<string, unknown>;
  arguments: Record<string, unknown>;
};

/** One Copilot tool switch in the workspace settings payload. */
export type TWorkspaceAITool = {
  key: string;
  label: string;
  kind: "read" | "write" | "destructive";
  enabled: boolean;
  requires_opt_in?: boolean;
};

/** One registry entity row in the workspace settings payload. */
export type TWorkspaceAIEntity = {
  key: string;
  label: string;
  scope: "project" | "workspace" | "user";
  writable: boolean;
  read_enabled: boolean;
  write_enabled: boolean;
  write_tools: string[];
};

/** The workspace Copilot settings payload (tools + per-entity switches). */
export type TWorkspaceAISettings = {
  tools: TWorkspaceAITool[];
  entities: TWorkspaceAIEntity[];
  search_by_meaning: TSearchByMeaningSettings;
};

/** The search-by-meaning section of the workspace AI settings payload. */
export type TSearchByMeaningSettings = {
  enabled: boolean;
  model: {
    name: string | null;
    source: "local" | "remote" | null;
    status: "not_installed" | "downloading" | "ready" | "error";
    dims: number | null;
    size_on_disk: number;
  };
  indexed_items: number;
  indexing: boolean;
};

/** What the settings screen sends back: the enabled tool set, plus optional
 * entity-level switches (the server stores the *disabled* set either way).
 * ``enabled_tools`` is optional so a client can toggle a single setting (for
 * example the search-by-meaning switch) without resending the whole tool list. */
export type TWorkspaceAISettingsUpdate = {
  enabled_tools?: string[];
  read_entities?: string[];
  write_entities?: string[];
  search_by_meaning?: boolean;
};

/** How the Copilot presents itself: a draggable/resizable floating window, or a
 * docked side panel that pushes page content aside. Per person, stored server-side. */
export type TCopilotWindowMode = "floating" | "docked";

/** Which edge a docked Copilot panel sits against. */
export type TCopilotDockSide = "left" | "right";

/** The user's Copilot window-mode preference as stored on the server. */
export type TUserCopilotSettings = {
  mode: TCopilotWindowMode;
  dock_side: TCopilotDockSide;
  /** Whether approval cards show the before/after diff by default (defaults true). */
  always_show_diffs?: boolean;
  /** Whether the copilot may store and read the user's personal memory (defaults true). */
  memory_enabled?: boolean;
  /** Whether the inline AI surfaces (``/ai``, selection menu, Continue writing) are on (defaults true). */
  inline_edits_enabled?: boolean;
  /** Whether the selection dropdown offers suggestions inferred from the selection
   * and its document (defaults true). Off leaves the free-text ask and "More". */
  selection_suggestions_enabled?: boolean;
  /** How a turn's live "Thinking" block is shown: collapsed once it ends
   * (default), kept expanded, or hidden. */
  reasoning_display?: "collapsed" | "expanded" | "hidden";
  /** Whether this workspace's admins allow app-native answers: work-item cards and
   * charts rendered from tool results instead of plain text (defaults true). */
  rich_results_workspace_enabled?: boolean;
  /** Whether the signed-in person sees the app-native answers (defaults true). */
  rich_results_enabled?: boolean;
  /** Whether this workspace's admins allow the Sources list under each answer (defaults true). */
  sources_workspace_enabled?: boolean;
  /** Whether the signed-in person sees the Sources list under each answer (defaults true). */
  sources_enabled?: boolean;
  /** Whether this workspace's admins allow the inline copilot entry points — the
   * Ask-copilot headers, row menus, Power-K command, comment actions and the
   * create-form suggestions (defaults true). */
  inline_entries_workspace_enabled?: boolean;
  /** Whether the signed-in person sees the inline copilot entry points (defaults true). */
  inline_entries_enabled?: boolean;
  /** Whether this workspace's admins allow "Insert into page" (defaults true). */
  insert_into_page_workspace_enabled?: boolean;
  /** Whether the signed-in person sees "Insert into page" (defaults true). */
  insert_into_page_enabled?: boolean;
};

/** What the settings screen sends back when the user changes their preference. */
export type TUserCopilotSettingsUpdate = Partial<TUserCopilotSettings>;

/** One entry in the user's personal copilot memory. */
export type TCopilotUserMemory = {
  id: string;
  text: string;
  source_message: string;
  created_at: string;
};

// ---------------------------------------------------------------------------
// Project file vault
// ---------------------------------------------------------------------------

export type TVaultFolder = {
  id: string;
  name: string;
  parent_id: string | null;
  sort_order: number;
  created_at: string;
  updated_at: string;
};

export type TVaultFile = {
  id: string;
  name: string;
  description: string;
  folder_id: string | null;
  sort_order: number;
  /** The FileAsset id, used to build the download URL. */
  asset_uuid: string;
  size: number;
  file_type: string | null;
  created_at: string;
  updated_at: string;
};

/** A reference to a vault item, used by the batch and trash endpoints. */
export type TVaultItemRef = { type: "file" | "folder"; id: string };

/** A trashed folder, as returned by the trash list. */
export type TVaultTrashFolder = {
  id: string;
  name: string;
  parent_id: string | null;
  deleted_at: string | null;
  files: number;
  folders: number;
};

/** A trashed file, as returned by the trash list. */
export type TVaultTrashFile = {
  id: string;
  name: string;
  folder_id: string | null;
  size: number;
  deleted_at: string | null;
};

export type TVaultTrash = { folders: TVaultTrashFolder[]; files: TVaultTrashFile[] };

/** One entry in the vault activity list. */
export type TVaultActivity = {
  id: string;
  verb: string;
  item_type: "file" | "folder";
  item_name: string;
  from_name: string;
  to_name: string;
  count: number;
  created_at: string;
  actor: { id: string; display_name: string; avatar_url: string | null } | null;
};

/** How a name clash is resolved on move/rename/upload. */
export type TVaultClash = "error" | "keep_both" | "replace" | "skip";

/** The sort order for a folder's contents. */
export type TVaultSort = "name" | "date_added" | "date_changed" | "size" | "type" | "my_order";

/** Response from requesting a presigned upload for a vault file. */
export type TVaultUploadTicket = {
  upload_data: Record<string, unknown>;
  asset_id: string;
};

// ---------------------------------------------------------------------------
// Proactive agents — settings (card 52)
// ---------------------------------------------------------------------------

/** One agent rule as the settings screens edit it. */
export type TCopilotAgentRule = {
  id: string;
  workspace: string;
  project: { id: string; name: string; identifier: string } | null;
  owner: { id: string; email?: string; display_name?: string } | null;
  kind: "workspace" | "personal";
  /** The shipped agent this rule came from, or an empty string for a written one. */
  builtin_key: string;
  name: string;
  instruction: string;
  trigger_type: "event" | "schedule";
  trigger_config: { events?: string[]; cron?: string; timezone?: string; filters?: Record<string, unknown> };
  /** Everything it may do, in one list: a destructive tool appearing here is a bug, not a coincidence. */
  allowed_tools: string[];
  enabled: boolean;
  /** Plain sentence for the UI when the rule cannot run right now. */
  paused_reason: string;
  paused_code: "" | "no_provider" | "budget" | "rate_limit" | "disabled" | "setting";
  daily_token_budget: number | null;
  max_runs_per_hour: number;
  delivery: "inbox" | "notification" | "email";
  next_run_at: string | null;
  can_run: boolean;
  run_blocked_reason: string;
  last_run: TCopilotAgentRun | null;
  /** "Every Monday at 09:00 (UTC)" — the trigger in the owner's words. */
  trigger_summary: string;
  /** The provider a background run will spend (the owner's personal one). */
  provider: string;
  /** Tokens this rule's runs used today. */
  tokens_today: number;
  /**
   * The options the person chose when adding this built-in (``stale_days``,
   * ``digest_frequency``). Empty for a written rule.
   */
  preferences?: Record<string, string | number | boolean>;
  created_at: string;
  updated_at: string;
};

/** One execution of an agent rule. */
export type TCopilotAgentRun = {
  id: string;
  rule_id: string;
  rule_name: string;
  trigger_summary: string;
  status: "queued" | "running" | "done" | "failed" | "skipped_budget" | "paused";
  prompt_tokens: number;
  completion_tokens: number;
  cached_tokens: number;
  proposals_created: number;
  trace_id: string;
  error: string;
  started_at: string | null;
  finished_at: string | null;
  created_at: string;
};

/** The rules list, plus what this caller may do with them. */
export type TCopilotAgentRulesPayload = {
  rules: TCopilotAgentRule[];
  permissions: {
    can_create_workspace: boolean;
    can_create_personal: boolean;
    members_can_create_rules: boolean;
  };
};

/** One shipped agent in the catalogue. */
export type TCopilotBuiltinAgent = {
  key: string;
  label: string;
  /** The one-line plain explanation shown next to it. */
  description: string;
  /** Whether the workspace (and, for a project screen, the project) offers it. */
  enabled: boolean;
  workspace_enabled?: boolean;
  project_enabled?: boolean;
  preferences?: string[];
};

/** What is actually true for one person, after every level is applied. */
export type TCopilotEffectiveAgentSettings = {
  workspace: {
    agents_enabled: boolean;
    approval_policy: "admins_only" | "admins_and_members" | string;
    members_can_approve: boolean;
    members_can_create_rules: boolean;
    is_admin: boolean;
    is_member: boolean;
  };
  project: { project_id: string | null; agents_enabled: boolean };
  personal: { suggest_only_agents: boolean; user_token_budget: number | null };
  agents: TCopilotBuiltinAgent[];
  permissions: {
    can_approve: boolean;
    can_create_workspace: boolean;
    can_create_personal: boolean;
    can_manage_workspace_agents: boolean;
    can_manage_project_agents: boolean;
  };
};

/** The workspace "AI settings → Agents" payload (admin). */
export type TWorkspaceAgentSettings = {
  agent_approval_policy: "admins_only" | "admins_and_members" | string;
  policies: string[];
  /** The master switch (and the kill switch). */
  agents_enabled: boolean;
  members_can_create_rules: boolean;
  /** The workspace's daily ceiling on what agents may spend, in tokens (null = no ceiling). */
  agent_daily_tokens?: number | null;
  /** How many failed runs in a row pause an agent (0 = never). */
  agent_max_consecutive_failures?: number;
  max_agent_daily_tokens?: number;
  max_consecutive_failures_limit?: number;
  /** Agent tokens spent today across the workspace. */
  agents_tokens_today?: number;
  builtins: TCopilotBuiltinAgent[];
  effective?: TCopilotEffectiveAgentSettings;
  /** Set by the kill switch: how many queued or running runs it stopped. */
  runs_stopped?: number;
  /** The admin allow switch per inline surface, for the surfaces an admin saved. */
  surfaces?: Record<string, boolean>;
  /** One plain sentence per surface, shown next to its switch. */
  surface_explanations?: Record<string, string>;
  safety?: TCopilotSafetySettings;
  /** Whether search by meaning is on for this workspace. */
  search_by_meaning?: boolean;
  /** Whether the copilot may have the model write a short title on each step (off by default). */
  llm_step_titles?: boolean;
  /** How much description history this workspace keeps, and the dedup window. */
  version_history?: TVersionHistorySettings;
  budgets?: TCopilotBudgets;
};

/** How many description versions a work item or page keeps. */
export type TVersionHistorySettings = {
  /** Versions kept per entity for this workspace. */
  limit: number;
  /** The instance-wide default the environment sets. */
  instance_limit: number;
  /** Seconds within which one author's saves collapse into one version (instance-wide). */
  dedup_window_seconds: number;
  range: { min: number; max: number; window_min: number; window_max: number };
};

/** A workspace's safety rails for big changes. */
export type TCopilotSafetySettings = {
  /** Proposed cards at or above this count become one plan to approve once. */
  plan_threshold_cards: number;
  /** Items at or above this count become a plan even with few cards. */
  plan_threshold_items: number;
  /** A single change touching more items than this is refused. */
  max_items_per_change: number;
  defaults: {
    plan_threshold_cards: number;
    plan_threshold_items: number;
    max_items_per_change: number;
  };
};

/** The workspace's daily token caps (null = no limit). */
export type TCopilotBudgets = {
  workspace_token_budget: number | null;
  user_token_budget: number | null;
};

/** What the workspace agents screen may change. */
export type TWorkspaceAgentSettingsUpdate = {
  agents_enabled?: boolean;
  agent_approval_policy?: string;
  members_can_create_rules?: boolean;
  /** The full list of built-in keys the workspace offers. */
  builtins?: string[];
  /** The workspace's daily ceiling on what agents may spend, in tokens (null = no ceiling). */
  agent_daily_tokens?: number | null;
  /** How many failed runs in a row pause a rule (0 = never). */
  agent_max_consecutive_failures?: number;
  /** The admin allow switch per inline surface; merged with what is saved. */
  surfaces?: Record<string, boolean>;
  /** The safety rails; any subset may be sent. */
  safety?: Partial<
    Pick<TCopilotSafetySettings, "plan_threshold_cards" | "plan_threshold_items" | "max_items_per_change">
  >;
  search_by_meaning?: boolean;
  /** Turn model-written step titles on or off for the workspace. */
  llm_step_titles?: boolean;
  /** How many versions to keep per work item/page; null puts the workspace back on the instance default. */
  version_history?: { limit: number | null };
  /** Daily token caps; null clears a cap (unlimited). */
  budgets?: Partial<Record<"workspace_token_budget" | "user_token_budget", number | null>>;
};

/** One rule's line in the monitoring panel (card 51). */
export type TCopilotAgentMonitorRow = {
  rule_id: string;
  name: string;
  kind: "workspace" | "personal" | string;
  builtin_key: string;
  owner: { id: string | null; name: string };
  project_id: string | null;
  enabled: boolean;
  paused_code: string;
  paused_reason: string;
  /** Runs that started in the window, split by how they ended. */
  runs: number;
  succeeded: number;
  failed: number;
  paused: number;
  skipped_budget: number;
  /** Prompt + completion tokens spent in the window. */
  tokens: number;
  tokens_today: number;
  last_run_at: string | null;
  /** The suggestions the runs produced, and how people answered them. */
  suggestions: number;
  accepted: number;
  rejected: number;
  expired: number;
  pending: number;
  answered: number;
  /** accepted / (accepted + rejected); null when nobody answered yet. */
  acceptance_rate: number | null;
  consecutive_failures: number;
};

/** What the workspace's agents did and cost (the monitoring panel). */
export type TCopilotAgentMonitor = {
  days: number;
  since: string;
  rules: TCopilotAgentMonitorRow[];
  totals: {
    rules: number;
    paused_rules: number;
    runs: number;
    succeeded: number;
    failed: number;
    paused: number;
    skipped_budget: number;
    tokens: number;
    suggestions: number;
    accepted: number;
    rejected: number;
    expired: number;
    pending: number;
    acceptance_rate: number | null;
  };
  /** The rules people reject most (noisiest first), so they can be tuned. */
  top_rejected: {
    rule_id: string;
    name: string;
    rejected: number;
    accepted: number;
    suggestions: number;
    acceptance_rate: number | null;
  }[];
  paused: { rule_id: string; name: string; paused_code: string; paused_reason: string }[];
  budget: { daily_tokens: number | null; tokens_today: number };
  viewer: { is_admin: boolean };
};

/** A project's own agent switches (project admin). */
export type TProjectAgentSettings = {
  enabled: boolean;
  disabled: string[];
  effective: TCopilotEffectiveAgentSettings;
  /** Intake triage / duplicate guard thresholds this project sets (card 50). */
  thresholds?: TProjectAgentThresholds;
  /** The copilot is on for this project (false narrows the whole workspace). */
  copilot_enabled?: boolean;
  /** This project takes part in search by meaning (false leaves it out). */
  indexed?: boolean;
};

/** The thresholds intake triage and the duplicate guard read. */
export type TProjectAgentThresholds = {
  /** 0..1: how similar two items must be before the guard calls it a duplicate. */
  similarity_cutoff: number;
  /** Which fields intake triage proposes. */
  triage_fields: string[];
  /**
   * How many quiet days make started work stale (the stale-work sweep and the
   * digest's "not moving" list). Null when the project has never set one; the
   * backend then uses ``defaults.stale_days``.
   */
  stale_days?: number | null;
  defaults: { similarity_cutoff: number; triage_fields: string[]; stale_days?: number };
  triage_field_choices: string[];
  /** The range a project may pick for ``stale_days``. */
  stale_days_range?: { min: number; max: number };
};

/** "My agents": one person's own switches. */
export type TCopilotMyAgentsSettings = {
  suggest_only_agents: boolean;
  /** ``HH:MM``, or blank to follow the rule's own schedule. */
  digest_time: string;
  digest_delivery: "inbox" | "notification" | "email" | string;
  workspace_agents_enabled?: boolean;
};

/** What "Run now" answers: what the agent would suggest, with nothing saved. */
export type TCopilotAgentRunNow = {
  status: TCopilotAgentRun["status"];
  report: string;
  suggestions: TAICopilotSuggestion[];
  blocked_reason: string;
  run: TCopilotAgentRun | null;
  rule: TCopilotAgentRule;
};
