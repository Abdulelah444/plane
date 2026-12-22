/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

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

/** Tasks a provider can be pinned to. Mirrors AI_TASK_KEYS on the API. */
export type TAIProviderTask = "chat" | "description" | "sections";

export type TAIProvider = {
  id: string;
  label: string;
  kind: TAIProviderKind;
  base_url: string;
  model: string;
  task_overrides: TAIProviderTask[];
  is_default: boolean;
  has_key: boolean;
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
  feedback?: TAICopilotMessageFeedback;
};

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

/** A server-computed readable preview of an ``update_work_item(s)`` proposal. */
export type TCopilotPreviewDiff = {
  tool: "update_work_item" | "update_work_items";
  /** Per-item change rows; capped for bulk, with ``count`` carrying the total. */
  items: Array<{ identifier: string; fields: TCopilotDiffField[] }>;
  count: number;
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

export type TAICopilotStreamEvent =
  | { type: "text_delta"; text: string }
  | {
      type: "tool_result";
      tool: string;
      result: Record<string, unknown>;
      id: string;
      arguments: Record<string, unknown>;
    }
  | { type: "tool_call_proposed"; action: TAICopilotAction }
  | { type: "plan_proposed"; plan: TCopilotPlan }
  | TAICopilotCardStatusEvent
  | { type: "error"; message: string }
  | { type: "stopped" }
  | { type: "done"; proposed: TAICopilotAction[]; stopped?: boolean };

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
