/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

// third party
import type { AxiosRequestConfig } from "axios";
// plane imports
import { API_BASE_URL } from "@plane/constants";
import type {
  TAIModelDiscovery,
  TAIProviderTestResult,
  TAICopilotChangeHistory,
  TAICopilotChangeHistoryFilters,
  TAICopilotDecision,
  TAICopilotFeedbackList,
  TAICopilotMessage,
  TAICopilotProposalRepropose,
  TAICopilotSessionMessage,
  TAICopilotSessionPayload,
  TAICopilotSessionSummary,
  TAICopilotSessionsPage,
  TAICopilotStreamEvent,
  TAICopilotSuggestionCount,
  TAICopilotSuggestionDecision,
  TAICopilotSuggestionInbox,
  TAICopilotSuggestionPermissions,
  TAICopilotUndoResult,
  TAIProvider,
  TAIProviderInput,
  TAISectionGenerationResult,
  TSelectionSuggestion,
  TSelectionSuggestionStreamEvent,
  TCopilotAgentMonitor,
  TCopilotAgentRule,
  TCopilotVisual,
  TCopilotAgentRulesPayload,
  TCopilotAgentRunNow,
  TCopilotAttachment,
  TCopilotDocument,
  TCopilotEffectiveAgentSettings,
  TCopilotMyAgentsSettings,
  TCopilotSessionAttachment,
  TCopilotUserMemory,
  TProjectAgentSettings,
  TProjectAISettings,
  TSearchByMeaningSettings,
  TWorkspaceAgentSettings,
  TWorkspaceAgentSettingsUpdate,
  TWorkspaceAISettings,
  TWorkspaceAISettingsUpdate,
  TUserCopilotSettings,
  TUserCopilotSettingsUpdate,
} from "@plane/types";
// services
import { APIService } from "../api.service";

const AI_PROVIDERS_URL = "/api/users/me/ai-providers/";

export class AICopilotService extends APIService {
  constructor(BASE_URL?: string) {
    super(BASE_URL || API_BASE_URL);
  }

  // Per-user providers -----------------------------------------------------

  async listProviders(): Promise<TAIProvider[]> {
    return this.get(AI_PROVIDERS_URL)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  /**
   * Whether AI is usable for the signed-in user. Unlike the instance config,
   * this is per-user and reflects a provider the user configured themselves.
   * ``is_personal_provider_configured`` is the copilot's preflight: it is false
   * when only the instance key exists, because the copilot refuses that key.
   */
  async getAIStatus(): Promise<{
    is_ai_configured: boolean;
    is_personal_provider_configured: boolean;
    provider_count: number;
    context_window: number | null;
  }> {
    return this.get("/api/users/me/ai-status/")
      .then((response) => response?.data)
      .catch(() => ({
        is_ai_configured: false,
        is_personal_provider_configured: false,
        provider_count: 0,
        context_window: null,
      }));
  }

  async retrieveProvider(providerId: string): Promise<TAIProvider> {
    return this.get(`${AI_PROVIDERS_URL}${providerId}/`)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async createProvider(data: TAIProviderInput): Promise<TAIProvider> {
    return this.post(AI_PROVIDERS_URL, data)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async updateProvider(providerId: string, data: Partial<TAIProviderInput>): Promise<TAIProvider> {
    return this.patch(`${AI_PROVIDERS_URL}${providerId}/`, data)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  /**
   * List the models an endpoint offers. For a saved provider the stored key is
   * used server-side, so ``api_key`` is only needed while adding a new one.
   */
  async discoverModels(data: { base_url: string; api_key?: string; provider_id?: string }): Promise<TAIModelDiscovery> {
    return this.post(`${AI_PROVIDERS_URL}models/`, data)
      .then((response) => response?.data)
      .catch((error) => {
        const payload = error?.response?.data;
        return { models: [], error: payload?.error ?? "Could not reach this endpoint." } as TAIModelDiscovery;
      });
  }

  /**
   * Prove a provider works by running a one-line completion. Listing models
   * only validates the URL and auth header, not that the key can generate.
   */
  async testProvider(data: {
    base_url: string;
    model: string;
    api_key?: string;
    provider_id?: string;
  }): Promise<TAIProviderTestResult> {
    return this.post(`${AI_PROVIDERS_URL}test/`, data)
      .then((response) => response?.data)
      .catch((error) => {
        const payload = error?.response?.data;
        return {
          ok: false,
          error: payload?.error ?? "Could not run the test.",
          latency_ms: null,
          message: null,
        } as TAIProviderTestResult;
      });
  }

  async deleteProvider(providerId: string): Promise<void> {
    return this.delete(`${AI_PROVIDERS_URL}${providerId}/`)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  // Per-user Copilot window-mode preference ---------------------------------

  async getUserCopilotSettings(): Promise<TUserCopilotSettings> {
    return this.get("/api/users/me/copilot-settings/")
      .then((response) => response?.data)
      .catch(() => ({ mode: "docked", dock_side: "right" }) as TUserCopilotSettings);
  }

  async updateUserCopilotSettings(data: TUserCopilotSettingsUpdate): Promise<TUserCopilotSettings> {
    return this.patch("/api/users/me/copilot-settings/", data)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  // Per-user personal copilot memory ---------------------------------------

  async listUserMemory(workspaceSlug: string): Promise<{ memories: TCopilotUserMemory[]; memory_enabled: boolean }> {
    return this.get(`/api/workspaces/${workspaceSlug}/ai/copilot/memory/`)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async createUserMemory(
    workspaceSlug: string,
    data: { text: string; source_message?: string }
  ): Promise<TCopilotUserMemory> {
    return this.post(`/api/workspaces/${workspaceSlug}/ai/copilot/memory/`, data)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async updateUserMemory(workspaceSlug: string, memoryId: string, data: { text: string }): Promise<TCopilotUserMemory> {
    return this.patch(`/api/workspaces/${workspaceSlug}/ai/copilot/memory/${memoryId}/`, data)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async deleteUserMemory(workspaceSlug: string, memoryId: string): Promise<void> {
    return this.delete(`/api/workspaces/${workspaceSlug}/ai/copilot/memory/${memoryId}/`)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async clearUserMemory(workspaceSlug: string): Promise<{ cleared: boolean }> {
    return this.delete(`/api/workspaces/${workspaceSlug}/ai/copilot/memory/clear/`)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  // Workspace copilot tool permissions ------------------------------------

  async getWorkspaceAISettings(workspaceSlug: string): Promise<TWorkspaceAISettings> {
    return this.get(`/api/workspaces/${workspaceSlug}/ai/settings/`)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async updateWorkspaceAISettings(
    workspaceSlug: string,
    data: TWorkspaceAISettingsUpdate
  ): Promise<TWorkspaceAISettings> {
    return this.patch(`/api/workspaces/${workspaceSlug}/ai/settings/`, data)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  // Proactive agents — settings (card 52) -------------------------------

  async listCopilotAgentRules(workspaceSlug: string): Promise<TCopilotAgentRulesPayload> {
    return this.get(`/api/workspaces/${workspaceSlug}/ai/copilot/agents/`)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async createCopilotAgentRule(workspaceSlug: string, data: Record<string, unknown>): Promise<TCopilotAgentRule> {
    return this.post(`/api/workspaces/${workspaceSlug}/ai/copilot/agents/`, data)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  /** Edit a rule. ``pause: true|false`` is the card's Pause/Resume action. */
  async updateCopilotAgentRule(
    workspaceSlug: string,
    ruleId: string,
    data: Record<string, unknown>
  ): Promise<TCopilotAgentRule> {
    return this.patch(`/api/workspaces/${workspaceSlug}/ai/copilot/agents/${ruleId}/`, data)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async deleteCopilotAgentRule(workspaceSlug: string, ruleId: string): Promise<void> {
    return this.delete(`/api/workspaces/${workspaceSlug}/ai/copilot/agents/${ruleId}/`)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  /** "Run now": what the agent would suggest, as the caller, saving nothing. */
  async runCopilotAgentNow(workspaceSlug: string, ruleId: string): Promise<TCopilotAgentRunNow> {
    return this.post(`/api/workspaces/${workspaceSlug}/ai/copilot/agents/${ruleId}/`, {})
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data ?? { error: "Could not run this agent." };
      });
  }

  async getWorkspaceAgentSettings(workspaceSlug: string): Promise<TWorkspaceAgentSettings> {
    return this.get(`/api/workspaces/${workspaceSlug}/ai/copilot/agents/settings/`)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async updateWorkspaceAgentSettings(
    workspaceSlug: string,
    data: TWorkspaceAgentSettingsUpdate
  ): Promise<TWorkspaceAgentSettings> {
    return this.patch(`/api/workspaces/${workspaceSlug}/ai/copilot/agents/settings/`, data)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  /** The shipped agents this caller may add, and whether each runs here. */
  async getCopilotBuiltinAgents(workspaceSlug: string, projectId?: string): Promise<TCopilotEffectiveAgentSettings> {
    const query = projectId ? `?project=${projectId}` : "";
    return this.get(`/api/workspaces/${workspaceSlug}/ai/copilot/agents/builtins/${query}`)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  /** Switch a built-in on: for the caller (personal) or the whole workspace. */
  async addCopilotBuiltinAgent(
    workspaceSlug: string,
    data: {
      builtin_key: string;
      kind?: "personal" | "workspace";
      project_id?: string | null;
      /** The digest's own choices: "weekly" (the default) or "daily". */
      digest_frequency?: "weekly" | "daily";
      /** How many quiet days make work count as stale. */
      stale_days?: number;
    }
  ): Promise<TCopilotAgentRule> {
    return this.post(`/api/workspaces/${workspaceSlug}/ai/copilot/agents/builtins/add/`, data)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  /** A project admin's own switches: which agents run in this project. */
  async getProjectAgentSettings(workspaceSlug: string, projectId: string): Promise<TProjectAgentSettings> {
    return this.get(`/api/workspaces/${workspaceSlug}/projects/${projectId}/ai/agents/`)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async updateProjectAgentSettings(
    workspaceSlug: string,
    projectId: string,
    data: {
      enabled?: boolean;
      disabled?: string[];
      similarity_cutoff?: number;
      triage_fields?: string[];
      /** Days that make started work stale; null clears it back to the default. */
      stale_days?: number | null;
      copilot_enabled?: boolean;
      indexed?: boolean;
    }
  ): Promise<TProjectAgentSettings> {
    return this.patch(`/api/workspaces/${workspaceSlug}/projects/${projectId}/ai/agents/`, data)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  /** What the workspace's agents did and cost over the last few days. */
  async getAgentMonitoring(workspaceSlug: string, days?: number): Promise<TCopilotAgentMonitor> {
    const query = days ? `?days=${days}` : "";
    return this.get(`/api/workspaces/${workspaceSlug}/ai/copilot/agents/monitoring/${query}`)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  /** "My agents": the caller's own on/off switch, digest time and channel. */
  async getMyAgentsSettings(workspaceSlug: string): Promise<TCopilotMyAgentsSettings> {
    return this.get(`/api/workspaces/${workspaceSlug}/ai/copilot/agents/mine/`)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async updateMyAgentsSettings(
    workspaceSlug: string,
    data: {
      /** The stored field name for the "my agents" switch (read back as ``suggest_only_agents``). */
      agents_enabled?: boolean;
      digest_time?: string;
      digest_delivery?: string;
    }
  ): Promise<TCopilotMyAgentsSettings> {
    return this.patch(`/api/workspaces/${workspaceSlug}/ai/copilot/agents/mine/`, data)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  // Search by meaning ------------------------------------------------------

  /** Download the recommended local embedding model in the background. */
  async downloadSearchByMeaningModel(workspaceSlug: string): Promise<{ search_by_meaning: TSearchByMeaningSettings }> {
    return this.post(`/api/workspaces/${workspaceSlug}/ai/search-by-meaning/download/`, {})
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  /** Turn search-by-meaning off and drop the workspace's stored vectors. */
  async removeSearchByMeaningModel(workspaceSlug: string): Promise<{ search_by_meaning: TSearchByMeaningSettings }> {
    return this.post(`/api/workspaces/${workspaceSlug}/ai/search-by-meaning/remove/`, {})
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  /** Configure a remote OpenAI-compatible embedding endpoint. */
  async configureSearchByMeaningRemote(
    workspaceSlug: string,
    data: { base_url: string; model: string; api_key?: string }
  ): Promise<{ search_by_meaning: TSearchByMeaningSettings }> {
    return this.post(`/api/workspaces/${workspaceSlug}/ai/search-by-meaning/remote/`, data)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  /** Prove a remote embedding endpoint works and report its dims. */
  async testSearchByMeaningRemote(
    workspaceSlug: string,
    data: { base_url: string; model: string; api_key?: string }
  ): Promise<{ ok: boolean; dims: number | null; error: string | null }> {
    return this.post(`/api/workspaces/${workspaceSlug}/ai/search-by-meaning/test/`, data)
      .then((response) => response?.data)
      .catch((error) => {
        const payload = error?.response?.data;
        return { ok: false, dims: null, error: payload?.error ?? "Could not run the test." };
      });
  }

  // Project section templates ---------------------------------------------

  async getProjectAISettings(workspaceSlug: string, projectId: string): Promise<TProjectAISettings> {
    return this.get(`/api/workspaces/${workspaceSlug}/projects/${projectId}/ai/settings/`)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async updateProjectAISettings(
    workspaceSlug: string,
    projectId: string,
    data: TProjectAISettings
  ): Promise<TProjectAISettings> {
    return this.patch(`/api/workspaces/${workspaceSlug}/projects/${projectId}/ai/settings/`, data)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  /**
   * Regenerate a single section. Used by the refresh control on a section
   * block; the source document is whatever the block already holds upstream,
   * or the one the user supplies at regenerate time.
   */
  async regenerateSection(
    workspaceSlug: string,
    projectId: string,
    data: { source: string; sectionKey: string }
  ): Promise<TAISectionGenerationResult> {
    return this.generateSections(workspaceSlug, projectId, {
      source: data.source,
      section_keys: [data.sectionKey],
      include_html: true,
      include_json: false,
    });
  }

  async generateSections(
    workspaceSlug: string,
    projectId: string,
    data: { source: string; section_keys?: string[]; include_html?: boolean; include_json?: boolean }
  ): Promise<TAISectionGenerationResult> {
    return this.post(`/api/workspaces/${workspaceSlug}/projects/${projectId}/ai/sections/generate/`, data)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  // Copilot conversation persistence --------------------------------------

  async getCopilotSession(workspaceSlug: string): Promise<TAICopilotSessionPayload> {
    return this.get(`/api/workspaces/${workspaceSlug}/ai/copilot/session/`)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async saveCopilotSession(
    workspaceSlug: string,
    data: { messages: TAICopilotSessionMessage[]; version: number }
  ): Promise<TAICopilotSessionPayload> {
    return this.put(`/api/workspaces/${workspaceSlug}/ai/copilot/session/`, data)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  /**
   * One page of the chat history, newest activity first (pinned chats above the
   * rest). ``search`` narrows to chats whose title or any message contains it.
   */
  async getCopilotSessions(
    workspaceSlug: string,
    params: { search?: string; limit?: number; offset?: number } = {}
  ): Promise<TAICopilotSessionsPage> {
    const query = new URLSearchParams();
    if (params.search?.trim()) query.set("search", params.search.trim());
    if (typeof params.limit === "number") query.set("limit", String(params.limit));
    if (typeof params.offset === "number") query.set("offset", String(params.offset));
    const suffix = query.toString() ? `?${query.toString()}` : "";
    return this.get(`/api/workspaces/${workspaceSlug}/ai/copilot/sessions/${suffix}`)
      .then((response) => ({
        sessions: (response?.data?.sessions ?? []) as TAICopilotSessionSummary[],
        total: Number(response?.data?.total ?? 0),
        hasMore: response?.data?.has_more === true,
      }))
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  /** Rename a past chat; an empty title reverts to the automatic one. */
  async renameCopilotSession(
    workspaceSlug: string,
    sessionId: string,
    title: string
  ): Promise<TAICopilotSessionPayload> {
    return this.patch(`/api/workspaces/${workspaceSlug}/ai/copilot/sessions/${sessionId}/`, { title })
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  /** Pin a past chat to the top of the history (or unpin it). */
  async setCopilotSessionPinned(
    workspaceSlug: string,
    sessionId: string,
    isPinned: boolean
  ): Promise<TAICopilotSessionPayload> {
    return this.patch(`/api/workspaces/${workspaceSlug}/ai/copilot/sessions/${sessionId}/`, { is_pinned: isPinned })
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  /** Delete a past chat for good (its messages go with it). */
  async deleteCopilotSession(workspaceSlug: string, sessionId: string): Promise<void> {
    return this.delete(`/api/workspaces/${workspaceSlug}/ai/copilot/sessions/${sessionId}/`)
      .then(() => undefined)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  /** Start a new chat: archives the active session and returns a fresh empty one. */
  async createCopilotSession(workspaceSlug: string): Promise<TAICopilotSessionPayload> {
    return this.post(`/api/workspaces/${workspaceSlug}/ai/copilot/sessions/`)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  /**
   * One chat as one plain, pasteable Markdown transcript (messages, tool calls,
   * approval decisions, tool results, failures), for copying into another
   * assistant. The server answers a download, so the body is read as text.
   */
  async exportCopilotSession(workspaceSlug: string, sessionId: string): Promise<string> {
    return this.get(`/api/workspaces/${workspaceSlug}/ai/copilot/sessions/${sessionId}/export/`, {}, {
      responseType: "text",
      transformResponse: [(data: unknown) => data],
    } as AxiosRequestConfig)
      .then((response) => String(response?.data ?? ""))
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async getCopilotSessionById(workspaceSlug: string, sessionId: string): Promise<TAICopilotSessionPayload> {
    return this.get(`/api/workspaces/${workspaceSlug}/ai/copilot/sessions/${sessionId}/`)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  /** Archive (true) or reopen — switch to — (false) a past chat. */
  async setCopilotSessionArchived(
    workspaceSlug: string,
    sessionId: string,
    isArchived: boolean
  ): Promise<TAICopilotSessionPayload> {
    return this.patch(`/api/workspaces/${workspaceSlug}/ai/copilot/sessions/${sessionId}/`, {
      is_archived: isArchived,
    })
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  /** Thumbs up/down on an assistant message, keyed by its stable message id. */
  async submitCopilotFeedback(
    workspaceSlug: string,
    data: { message_id: string; rating: "up" | "down"; note?: string; session_id?: string }
  ): Promise<{ id: string | null; message_id: string; rating: "up" | "down" | null; session_id: string }> {
    return this.post(`/api/workspaces/${workspaceSlug}/ai/copilot/feedback/`, data)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  /** The workspace admins' list of every copilot rating, newest first. */
  async getCopilotFeedback(workspaceSlug: string): Promise<TAICopilotFeedbackList> {
    return this.get(`/api/workspaces/${workspaceSlug}/ai/copilot/feedback/list/`)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  /**
   * The workspace's applied copilot changes, filtered and paginated. Admins see
   * the whole workspace; members see their own. Pass filters as query params.
   */
  async getCopilotChangeHistory(
    workspaceSlug: string,
    filters: TAICopilotChangeHistoryFilters = {}
  ): Promise<TAICopilotChangeHistory> {
    const params = new URLSearchParams();
    for (const [key, value] of Object.entries(filters)) {
      if (value !== undefined && value !== null) params.set(key, String(value));
    }
    const query = params.toString();
    return this.get(`/api/workspaces/${workspaceSlug}/ai/copilot/changes/${query ? `?${query}` : ""}`)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  // Proactive agents' suggestion inbox -------------------------------------

  /**
   * The agent suggestions this caller may see. ``status`` is ``open`` (the
   * default), ``done`` or ``all``; the response also carries the caller's
   * permissions and the open count.
   */
  async getCopilotSuggestions(
    workspaceSlug: string,
    params: {
      status?: "open" | "done" | "all";
      rule?: string;
      tool?: string;
      project?: string;
      page?: number;
      page_size?: number;
    } = {}
  ): Promise<TAICopilotSuggestionInbox> {
    const search = new URLSearchParams();
    for (const [key, value] of Object.entries(params)) {
      if (value !== undefined && value !== null && value !== "") search.set(key, String(value));
    }
    const query = search.toString();
    return this.get(`/api/workspaces/${workspaceSlug}/ai/copilot/suggestions/${query ? `?${query}` : ""}`)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data ?? { error: "The suggestions could not be loaded." };
      });
  }

  /** Just the open count and the caller's permissions (the launcher badge). */
  async getCopilotSuggestionCount(
    workspaceSlug: string
  ): Promise<{ count: TAICopilotSuggestionCount; permissions: TAICopilotSuggestionPermissions }> {
    return this.get(`/api/workspaces/${workspaceSlug}/ai/copilot/suggestions/?count=1`)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data ?? { error: "The suggestions could not be loaded." };
      });
  }

  /**
   * Decide one suggestion: approve (executes it as this user), reject, snooze,
   * unsnooze, or pause the rule that produced it.
   */
  async decideCopilotSuggestion(
    workspaceSlug: string,
    proposalId: string,
    body: { action: "approve" | "reject" | "snooze" | "unsnooze" | "pause_rule"; minutes?: number; note?: string }
  ): Promise<TAICopilotSuggestionDecision> {
    return this.post(`/api/workspaces/${workspaceSlug}/ai/copilot/suggestions/${proposalId}/decide/`, body)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data ?? { error: "The suggestion could not be decided." };
      });
  }

  // Copilot ----------------------------------------------------------------

  /** Upload a file dropped into the chat; returns its attachment reference. */
  async uploadAttachment(workspaceSlug: string, file: File): Promise<TCopilotAttachment> {
    const form = new FormData();
    form.append("file", file);

    return this.post(`/api/workspaces/${workspaceSlug}/ai/copilot/attachments/`, form, {
      headers: { "Content-Type": "multipart/form-data" },
    })
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data ?? { error: "The file could not be uploaded." };
      });
  }

  /**
   * Continue a turn after the user approved or rejected a card. Streams the
   * model's continuation with the same event shapes as ``streamCopilotTurn``.
   */
  async resumeCopilotTurn(
    workspaceSlug: string,
    data: {
      messages: TAICopilotMessage[];
      context?: Record<string, unknown>;
      read_memory?: { tool: string; result: Record<string, unknown> }[];
      turn: Record<string, unknown>;
      decision: TAICopilotDecision;
      /** The conversation's visuals, so the continuation's message keeps them. */
      imported_visuals?: TCopilotVisual[];
      /** The provider id chosen in the chat's model picker, overriding the default. */
      provider_id?: string | null;
    },
    handlers: {
      onEvent: (event: TAICopilotStreamEvent) => void;
      signal?: AbortSignal;
    }
  ): Promise<void> {
    const response = await fetch(`${this.baseURL}/api/workspaces/${workspaceSlug}/ai/copilot/resume/`, {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
      signal: handlers.signal,
    });

    if (!response.ok) {
      const payload = await response.json().catch(() => ({}));
      throw payload?.error ? payload : { error: "The copilot could not continue." };
    }

    if (!response.body) throw { error: "Streaming is not supported by this browser." };
    const body = response.body;

    const reader = body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      // Sequential by nature: each chunk must be decoded before the next read
      // can be appended to the buffer, so this cannot be parallelised.
      // oxlint-disable-next-line no-await-in-loop
      const { done, value } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });
      const chunks = buffer.split("\n\n");
      buffer = chunks.pop() ?? "";

      for (const chunk of chunks) {
        const line = chunk.trim();
        if (!line.startsWith("data:")) continue;
        try {
          handlers.onEvent(JSON.parse(line.slice(5).trim()) as TAICopilotStreamEvent);
        } catch {
          // A malformed event should not kill the stream.
        }
      }
    }
  }

  /**
   * Stream one tool-free inline edit for the editor (``/ai`` slash command,
   * selection menu, "Continue writing"). The server streams ``text_delta``
   * events then a terminal ``done``/``error``, matching the turn loop's shapes.
   */
  async streamInlineEdit(
    workspaceSlug: string,
    data: {
      task: string;
      prompt?: string;
      selection?: string;
      document?: string;
      tone?: string;
      language?: string;
    },
    handlers: {
      onEvent: (event: TAICopilotStreamEvent) => void;
      signal?: AbortSignal;
    }
  ): Promise<void> {
    const response = await fetch(`${this.baseURL}/api/workspaces/${workspaceSlug}/ai/copilot/inline-edit/`, {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
      signal: handlers.signal,
    });

    if (!response.ok) {
      const payload = await response.json().catch(() => ({}));
      throw payload?.error ? payload : { error: "The inline edit could not start." };
    }

    if (!response.body) throw { error: "Streaming is not supported by this browser." };
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      // Sequential by nature: each chunk must be decoded before the next read.
      // oxlint-disable-next-line no-await-in-loop
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const chunks = buffer.split("\n\n");
      buffer = chunks.pop() ?? "";
      for (const chunk of chunks) {
        const line = chunk.trim();
        if (!line.startsWith("data:")) continue;
        try {
          handlers.onEvent(JSON.parse(line.slice(5).trim()) as TAICopilotStreamEvent);
        } catch {
          // A malformed event should not kill the stream.
        }
      }
    }
  }

  /**
   * What to do with the selected text: three to five actions for *this*
   * selection. Streams, so the dropdown can fill in: `onEvent` sees `instant`
   * (the rows chosen by rule, before any model call), `suggestions` (partial,
   * then complete) and `done`. A surface with no provider gets an empty
   * `suggestions` event rather than an error.
   */
  async streamSelectionSuggestions(
    workspaceSlug: string,
    data: { selection: string; context?: Record<string, unknown>; cached?: TSelectionSuggestion[] },
    handlers: {
      onEvent: (event: TSelectionSuggestionStreamEvent) => void;
      signal?: AbortSignal;
    }
  ): Promise<void> {
    const response = await fetch(`${this.baseURL}/api/workspaces/${workspaceSlug}/ai/copilot/selection-suggestions/`, {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
      signal: handlers.signal,
    });

    if (!response.ok) {
      const payload = await response.json().catch(() => ({}));
      throw payload?.error ? payload : { error: "The suggestions could not start." };
    }
    // A switched-off setting answers a plain (non-streamed) refusal: nothing to read.
    if (!(response.headers.get("content-type") ?? "").includes("text/event-stream")) {
      const payload = await response.json().catch(() => ({}));
      handlers.onEvent({
        type: "suggestions",
        items: [],
        partial: false,
        reason: payload?.error ?? "Suggestions are off.",
      });
      return;
    }
    if (!response.body) {
      handlers.onEvent({
        type: "suggestions",
        items: [],
        partial: false,
        reason: "Streaming is not supported by this browser.",
      });
      return;
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    while (true) {
      // Sequential by nature: each chunk must be decoded before the next read.
      // oxlint-disable-next-line no-await-in-loop
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const chunks = buffer.split("\n\n");
      buffer = chunks.pop() ?? "";
      for (const chunk of chunks) {
        const line = chunk.trim();
        if (!line.startsWith("data:")) continue;
        try {
          handlers.onEvent(JSON.parse(line.slice(5).trim()) as TSelectionSuggestionStreamEvent);
        } catch {
          // A malformed event should not kill the stream.
        }
      }
    }
  }

  /**
   * Record which kind of suggestion was picked, so the ranking can favour the
   * kinds that work in this context. Only the kind and the context are sent —
   * never the text.
   */
  async recordSelectionPick(
    workspaceSlug: string,
    data: { kind: string; text_kind?: string; section_key?: string }
  ): Promise<void> {
    await this.post(`/api/workspaces/${workspaceSlug}/ai/copilot/selection-picks/`, data);
  }

  /**
   * Suggested labels, assignee, priority and module for a work item being written.
   * Read-only: the server validates every id against the project's own choices,
   * and the person applies each suggestion themselves.
   */
  async getWorkItemSuggestions(
    workspaceSlug: string,
    projectId: string,
    data: { title: string; description?: string }
  ): Promise<{
    label_ids: string[];
    assignee_id: string | null;
    priority: string | null;
    module_id: string | null;
    state_id: string | null;
  }> {
    return this.post(`/api/workspaces/${workspaceSlug}/projects/${projectId}/ai/copilot/work-item-suggestions/`, data)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data ?? { error: "The suggestions could not be loaded." };
      });
  }

  /**
   * Mint one pending proposal for a write the app itself asks for on the user's
   * click — a visual placed from the chat. The server fixes the tool and still
   * applies the workspace's switches and the approval it always applies.
   */
  async createCopilotProposal(
    workspaceSlug: string,
    data: { tool: string; arguments: Record<string, unknown>; messages?: TAICopilotMessage[] }
  ): Promise<TAICopilotProposalRepropose> {
    return this.post(`/api/workspaces/${workspaceSlug}/ai/copilot/proposals/`, data)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data ?? { error: "The proposal could not be created." };
      });
  }

  /** Re-present an expired proposal as a fresh pending one (new server id). */
  async reproposeProposal(workspaceSlug: string, proposalId: string): Promise<TAICopilotProposalRepropose> {
    return this.post(`/api/workspaces/${workspaceSlug}/ai/copilot/proposals/${proposalId}/repropose/`, {})
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data ?? { error: "The proposal could not be re-proposed." };
      });
  }

  /** Undo an applied copilot change; ``mode`` resolves a conflict (force/untouched). */
  async undoProposal(
    workspaceSlug: string,
    proposalId: string,
    mode?: "force" | "untouched"
  ): Promise<TAICopilotUndoResult> {
    return this.post(`/api/workspaces/${workspaceSlug}/ai/copilot/proposals/${proposalId}/undo/`, { mode })
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data ?? { error: "The change could not be undone." };
      });
  }

  /** Re-run an undone copilot change, as the user, so it can be undone again. */
  async redoProposal(
    workspaceSlug: string,
    proposalId: string
  ): Promise<{ redone: boolean; result: Record<string, unknown> }> {
    return this.post(`/api/workspaces/${workspaceSlug}/ai/copilot/proposals/${proposalId}/redo/`, {})
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data ?? { error: "The change could not be redone." };
      });
  }

  /**
   * Start one copilot turn in the background. Returns the turn id the client
   * then streams from ``streamCopilotTurnEvents``. The model no longer runs in
   * this request, so a dropped connection never kills the turn.
   */
  async startCopilotTurn(
    workspaceSlug: string,
    data: {
      messages: TAICopilotMessage[];
      context?: Record<string, unknown>;
      read_memory?: { tool: string; result: Record<string, unknown> }[];
      /**
       * The visuals the conversation already shows, sent back so the assistant
       * message that this turn stores can render them — a reload and a stream
       * draw the same diagram.
       */
      imported_visuals?: TCopilotVisual[];
      /** The provider id chosen in the chat's model picker, overriding the default. */
      provider_id?: string | null;
    }
  ): Promise<{
    turn_id: string;
    pasted_attachments?: TCopilotSessionAttachment[];
    documents?: TCopilotDocument[];
  }> {
    return this.post(`/api/workspaces/${workspaceSlug}/ai/copilot/stream/`, data)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data ?? { error: "The copilot could not start." };
      });
  }

  /** Ask a running turn to stop between chunks or tool calls. */
  async cancelCopilotTurn(workspaceSlug: string, turnId: string): Promise<void> {
    await this.post(`/api/workspaces/${workspaceSlug}/ai/copilot/turns/${turnId}/cancel/`, {}).catch((error) => {
      throw error?.response?.data ?? { error: "The copilot could not be stopped." };
    });
  }

  /**
   * Stream one background turn's events from its Redis stream, resuming from the
   * last SSE id after a dropped connection. Parses the ``id:`` and ``data:``
   * lines of each event so a reconnect replays exactly what the client missed.
   */
  async streamCopilotTurnEvents(
    workspaceSlug: string,
    turnId: string,
    handlers: {
      onEvent: (event: TAICopilotStreamEvent) => void;
      signal?: AbortSignal;
    }
  ): Promise<void> {
    const signal = handlers.signal;
    let lastEventId: string | undefined;
    const MAX_ATTEMPTS = 20;

    for (let attempt = 0; attempt < MAX_ATTEMPTS; attempt++) {
      if (signal?.aborted) return;
      const suffix = lastEventId ? `?last_id=${encodeURIComponent(lastEventId)}` : "";
      const url = `${this.baseURL}/api/workspaces/${workspaceSlug}/ai/copilot/turns/${turnId}/events/${suffix}`;

      let response: Response;
      try {
        // oxlint-disable-next-line no-await-in-loop
        response = await fetch(url, {
          credentials: "include",
          headers: { Accept: "text/event-stream" },
          signal,
        });
      } catch {
        // A dropped connection: back off briefly and resume from the last id.
        if (signal?.aborted) return;
        // oxlint-disable-next-line no-await-in-loop
        await new Promise((resolve) => setTimeout(resolve, Math.min(200 * 2 ** attempt, 3000)));
        continue;
      }

      if (!response.ok) {
        // oxlint-disable-next-line no-await-in-loop
        const payload = await response.json().catch(() => ({}));
        throw payload?.error ? payload : { error: "The copilot could not start." };
      }
      if (!response.body) throw { error: "Streaming is not supported by this browser." };

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let terminal = false;

      while (true) {
        // Sequential by nature: each chunk must decode before the next read.
        // oxlint-disable-next-line no-await-in-loop
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const frames = buffer.split("\n\n");
        buffer = frames.pop() ?? "";
        for (const frame of frames) {
          let id: string | undefined;
          let data: string | undefined;
          for (const line of frame.split("\n")) {
            if (line.startsWith("id:")) id = line.slice(3).trim();
            else if (line.startsWith("data:")) data = line.slice(5).trim();
          }
          if (id) lastEventId = id;
          if (!data) continue;
          try {
            const event = JSON.parse(data) as TAICopilotStreamEvent;
            // The Redis stream entry id is the turn's sequence number: the
            // client renders parts in this order, never regrouping by kind.
            event.seq = id;
            handlers.onEvent(event);
            if (event.type === "done" || event.type === "error" || event.type === "stopped") terminal = true;
          } catch {
            // A malformed event should not kill the stream.
          }
        }
        if (terminal) break;
      }

      if (terminal) return;
      // The server closed without a terminal event; retry from the last id.
      if (signal?.aborted) return;
    }

    throw { error: "Lost the connection to the copilot." };
  }
}
