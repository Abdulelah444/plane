/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useMemo, useState } from "react";
import { observer } from "mobx-react";
import useSWR from "swr";
// plane imports
import { Button } from "@makeplane/propel/components/button";
import { ThumbsDownOutline, ThumbsUpOutline } from "@makeplane/propel/icons";
import { setToast } from "@plane/blocks/toast";
import { AICopilotService } from "@plane/services";
import type {
  TAICopilotFeedback,
  TCopilotBudgets,
  TCopilotSafetySettings,
  TSearchByMeaningSettings,
  TVersionHistorySettings,
  TWorkspaceAIEntity,
  TWorkspaceAITool,
} from "@plane/types";
import { cn } from "@plane/utils";
// local imports
import { WorkspaceAgentsSettings } from "./agents-settings";
import { CopilotChangeHistory } from "./copilot-change-history";
import {
  WorkspaceBudgetsSection,
  WorkspaceInlineAISection,
  WorkspaceSafetySection,
  WorkspaceStepTitlesSection,
  WorkspaceVersionHistorySection,
  useWorkspaceCopilotSettings,
} from "./copilot-sections";

const copilotService = new AICopilotService();

type Props = {
  workspaceSlug: string;
  isAdmin: boolean;
};

const MODEL_STATUS_LABEL: Record<TSearchByMeaningSettings["model"]["status"], string> = {
  not_installed: "Not installed",
  downloading: "Downloading…",
  ready: "Ready",
  error: "Error",
};

/** The "Search by meaning" section: the per-workspace switch plus the shared
 * embedding model registry (download / remove / remote endpoint). */
const SearchByMeaningSection = observer(function SearchByMeaningSection({
  workspaceSlug,
  isAdmin,
  settings,
  onChanged,
}: {
  workspaceSlug: string;
  isAdmin: boolean;
  settings: TSearchByMeaningSettings;
  onChanged: (next: TSearchByMeaningSettings) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [showRemote, setShowRemote] = useState(false);
  const [remote, setRemote] = useState({ base_url: "", model: "", api_key: "" });
  const [testResult, setTestResult] = useState<{ ok: boolean; dims: number | null; error: string | null } | null>(null);

  const model = settings.model;
  const isReady = model.status === "ready";

  const toggle = async () => {
    setBusy(true);
    try {
      const next = await copilotService.updateWorkspaceAISettings(workspaceSlug, {
        search_by_meaning: !settings.enabled,
      });
      onChanged(next.search_by_meaning);
    } catch {
      setToast({ type: "error", title: "Error", message: "Could not change search by meaning." });
    } finally {
      setBusy(false);
    }
  };

  const download = async () => {
    setBusy(true);
    try {
      const result = await copilotService.downloadSearchByMeaningModel(workspaceSlug);
      onChanged(result.search_by_meaning);
      setToast({ type: "success", title: "Downloading", message: "The model is downloading in the background." });
    } catch {
      setToast({ type: "error", title: "Error", message: "Could not start the download." });
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    setBusy(true);
    try {
      const result = await copilotService.removeSearchByMeaningModel(workspaceSlug);
      onChanged(result.search_by_meaning);
      setToast({ type: "success", title: "Removed", message: "Search by meaning is off and the index was cleared." });
    } catch {
      setToast({ type: "error", title: "Error", message: "Could not remove the model." });
    } finally {
      setBusy(false);
    }
  };

  const testRemote = async () => {
    setBusy(true);
    setTestResult(null);
    try {
      const result = await copilotService.testSearchByMeaningRemote(workspaceSlug, remote);
      setTestResult(result);
    } finally {
      setBusy(false);
    }
  };

  const saveRemote = async () => {
    setBusy(true);
    try {
      const result = await copilotService.configureSearchByMeaningRemote(workspaceSlug, remote);
      onChanged(result.search_by_meaning);
      setShowRemote(false);
      setToast({ type: "success", title: "Saved", message: "The remote embedding endpoint is configured." });
    } catch (error) {
      setToast({
        type: "error",
        title: "Error",
        message: (error as { error?: string })?.error ?? "Could not save the endpoint.",
      });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-col gap-1">
        <h3 className="text-h6-medium text-primary">Search by meaning</h3>
        <p className="text-body-sm-regular text-tertiary">
          Let the copilot find work items, pages and modules by what they mean, not just the words they contain. Needs
          an embedding model — a small local one you can download with one click, or a remote endpoint.
        </p>
      </div>

      <div className="flex flex-col divide-y divide-subtle rounded-md border border-subtle">
        <label
          className={cn(
            "flex items-center justify-between gap-4 px-4 py-3",
            isAdmin ? "cursor-pointer" : "cursor-not-allowed opacity-70"
          )}
        >
          <span className="text-body-sm-regular text-primary">Search by meaning</span>
          <input
            type="checkbox"
            className="size-4"
            checked={settings.enabled}
            disabled={!isAdmin || busy}
            onChange={toggle}
          />
        </label>

        <div className="flex flex-col gap-2 px-4 py-3">
          <div className="flex items-center justify-between gap-4">
            <span className="text-caption-sm-regular text-tertiary">Model</span>
            <span className="text-caption-sm-regular text-secondary">
              {model.name ?? "None"} · {MODEL_STATUS_LABEL[model.status]}
              {model.dims ? ` · ${model.dims} dims` : ""}
            </span>
          </div>
          {model.status === "error" && (
            <p className="text-caption-sm-regular text-danger-primary">The last attempt failed. Try again.</p>
          )}
          {isAdmin && (
            <div className="flex items-center gap-2">
              {!isReady && (
                <Button
                  variant="secondary"
                  size="sm"
                  stretch="auto"
                  label="Download"
                  onClick={download}
                  loading={busy}
                />
              )}
              {isReady && (
                <Button variant="secondary" size="sm" stretch="auto" label="Remove" onClick={remove} loading={busy} />
              )}
              <Button
                variant="secondary"
                size="sm"
                stretch="auto"
                label="Use a remote endpoint"
                onClick={() => setShowRemote((v) => !v)}
              />
            </div>
          )}
        </div>

        {showRemote && isAdmin && (
          <div className="flex flex-col gap-2 px-4 py-3">
            <input
              className="rounded-md border border-subtle px-3 py-2 text-body-sm-regular"
              placeholder="Base URL (e.g. https://api.openai.com/v1)"
              value={remote.base_url}
              onChange={(e) => setRemote((r) => ({ ...r, base_url: e.target.value }))}
            />
            <input
              className="rounded-md border border-subtle px-3 py-2 text-body-sm-regular"
              placeholder="Model (e.g. text-embedding-3-small)"
              value={remote.model}
              onChange={(e) => setRemote((r) => ({ ...r, model: e.target.value }))}
            />
            <input
              className="rounded-md border border-subtle px-3 py-2 text-body-sm-regular"
              placeholder="API key (optional for local endpoints)"
              type="password"
              value={remote.api_key}
              onChange={(e) => setRemote((r) => ({ ...r, api_key: e.target.value }))}
            />
            {testResult && (
              <p
                className={cn("text-caption-sm-regular", testResult.ok ? "text-accent-primary" : "text-danger-primary")}
              >
                {testResult.ok ? `Works — ${testResult.dims} dimensions.` : testResult.error}
              </p>
            )}
            <div className="flex items-center gap-2">
              <Button variant="secondary" size="sm" stretch="auto" label="Test" onClick={testRemote} loading={busy} />
              <Button variant="primary" size="sm" stretch="auto" label="Save" onClick={saveRemote} loading={busy} />
            </div>
          </div>
        )}
      </div>
    </div>
  );
});

// Draft keys: a bare tool key for the tool switches, and `entity:read:<key>` /
// `entity:write:<key>` for the per-entity switches.
const readKey = (key: string) => `entity:read:${key}`;
const writeKey = (key: string) => `entity:write:${key}`;

/** The workspace admins' list of every copilot rating. */
function renderFeedback(items: TAICopilotFeedback[]) {
  if (items.length === 0) {
    return (
      <p className="text-caption-sm-regular text-tertiary">
        No ratings yet. Thumbs appear on each answer in the copilot.
      </p>
    );
  }
  return (
    <div className="flex flex-col divide-y divide-subtle rounded-md border border-subtle">
      {items.map((item) => (
        <div key={item.id} className="flex items-start gap-3 px-4 py-3">
          <span className="mt-0.5 flex size-5 shrink-0 items-center justify-center">
            {item.rating === "up" ? (
              <ThumbsUpOutline className="size-4 text-accent-primary" />
            ) : (
              <ThumbsDownOutline className="size-4 text-danger-primary" />
            )}
          </span>
          <div className="flex min-w-0 flex-col gap-0.5">
            <p className="truncate text-body-sm-regular text-secondary">{item.user.display_name || item.user.email}</p>
            <p className="line-clamp-2 text-caption-sm-regular text-tertiary">
              {item.message_preview || "A copilot answer"}
              {item.note ? ` — ${item.note}` : ""}
            </p>
          </div>
        </div>
      ))}
    </div>
  );
}

/**
 * Workspace-level copilot permissions.
 *
 * Two dimensions, both stored server-side as a *disabled* set:
 *
 * - Copilot tools — one switch per action (read / write / destructive). A tool
 *   that is switched off is removed from the model's tool list, so the copilot
 *   never attempts it.
 * - Entities — one switch per registry entity. The read switch controls whether
 *   the general tools (list / get / search / describe) may return that entity;
 *   the write switch folds every write tool that mutates the entity into the
 *   disabled set.
 */
export const WorkspaceAISettingsForm = observer(function WorkspaceAISettingsForm(props: Props) {
  const { workspaceSlug, isAdmin } = props;
  const settingsKey = `WORKSPACE_AI_SETTINGS_${workspaceSlug}`;
  const { data, mutate, isLoading } = useSWR(settingsKey, () => copilotService.getWorkspaceAISettings(workspaceSlug));

  const [draft, setDraft] = useState<Record<string, boolean> | null>(null);
  const [isSaving, setIsSaving] = useState(false);
  const [searchByMeaning, setSearchByMeaning] = useState<TSearchByMeaningSettings | null>(null);
  // The three sections card 52 adds beside the tools: each saves on its own, so
  // the live values are kept here and seeded from the one settings fetch.
  const { data: copilotSettings, mutate: mutateCopilotSettings } = useWorkspaceCopilotSettings(workspaceSlug);
  const [liveSurfaces, setLiveSurfaces] = useState<Record<string, boolean> | null>(null);
  const [liveSafety, setLiveSafety] = useState<TCopilotSafetySettings | null>(null);
  const [liveBudgets, setLiveBudgets] = useState<TCopilotBudgets | null>(null);
  const [liveAgentBudget, setLiveAgentBudget] = useState<number | null>(null);
  const [liveVersionHistory, setLiveVersionHistory] = useState<TVersionHistorySettings | null>(null);
  const [liveStepTitles, setLiveStepTitles] = useState<boolean | null>(null);
  const stepTitles = liveStepTitles ?? copilotSettings?.llm_step_titles ?? false;
  const surfaces = liveSurfaces ?? copilotSettings?.surfaces;
  const safety = liveSafety ?? copilotSettings?.safety;
  const budgets = liveBudgets ?? copilotSettings?.budgets;
  const versionHistory = liveVersionHistory ?? copilotSettings?.version_history;

  // Admins also see every copilot rating. Fetch only when admin, so members
  // never pay (or see) the feedback surface.
  const feedbackKey = `WORKSPACE_COPILOT_FEEDBACK_${workspaceSlug}`;
  const { data: feedbackData, isLoading: isFeedbackLoading } = useSWR(isAdmin ? feedbackKey : null, () =>
    copilotService.getCopilotFeedback(workspaceSlug)
  );

  const tools = useMemo(() => data?.tools ?? [], [data]);
  const entities = useMemo(() => data?.entities ?? [], [data]);
  const searchByMeaningValue = useMemo(() => searchByMeaning ?? data?.search_by_meaning, [searchByMeaning, data]);

  const baseMap = useMemo(() => {
    const map: Record<string, boolean> = {};
    for (const tool of tools) map[tool.key] = tool.enabled;
    for (const entity of entities) {
      map[readKey(entity.key)] = entity.read_enabled;
      if (entity.writable) map[writeKey(entity.key)] = entity.write_enabled;
    }
    return map;
  }, [tools, entities]);

  // Edits are local until saved, so toggling off and on again is free.
  const enabledMap = useMemo(() => draft ?? baseMap, [draft, baseMap]);

  const grouped = useMemo(
    () => ({
      read: tools.filter((tool) => tool.kind === "read"),
      write: tools.filter((tool) => tool.kind === "write"),
      destructive: tools.filter((tool) => tool.kind === "destructive"),
    }),
    [tools]
  );

  const isDirty = draft !== null;

  const toggle = (key: string) => {
    setDraft((previous) => {
      const base = previous ?? baseMap;
      return { ...base, [key]: !base[key] };
    });
  };

  const handleSave = async () => {
    setIsSaving(true);
    try {
      const enabledTools = Object.entries(enabledMap)
        .filter(([key, enabled]) => !key.startsWith("entity:") && enabled)
        .map(([key]) => key);
      const readEntities = entities.filter((entity) => enabledMap[readKey(entity.key)]).map((entity) => entity.key);
      const writeEntities = entities
        .filter((entity) => entity.writable && enabledMap[writeKey(entity.key)])
        .map((entity) => entity.key);

      const result = await copilotService.updateWorkspaceAISettings(workspaceSlug, {
        enabled_tools: enabledTools,
        read_entities: readEntities,
        write_entities: writeEntities,
      });
      await mutate(result, { revalidate: false });
      setDraft(null);
      setSearchByMeaning(null);
      setToast({ type: "success", title: "Saved", message: "Copilot settings updated." });
    } catch {
      setToast({ type: "error", title: "Error", message: "Could not save the copilot settings." });
    } finally {
      setIsSaving(false);
    }
  };

  const renderGroup = (title: string, description: string, items: TWorkspaceAITool[]) => {
    if (items.length === 0) return null;
    return (
      <div className="flex flex-col gap-2">
        <div className="flex flex-col">
          <h4 className="text-body-sm-medium text-primary">{title}</h4>
          <p className="text-caption-sm-regular text-tertiary">{description}</p>
        </div>
        <div className="flex flex-col divide-y divide-subtle rounded-md border border-subtle">
          {items.map((tool) => {
            const enabled = enabledMap[tool.key] ?? false;
            return (
              <label
                key={tool.key}
                className={cn(
                  "flex items-center justify-between gap-4 px-4 py-3",
                  isAdmin ? "cursor-pointer" : "cursor-not-allowed opacity-70"
                )}
              >
                <span className="text-body-sm-regular text-primary">{tool.label}</span>
                <input
                  type="checkbox"
                  className="size-4"
                  checked={enabled}
                  disabled={!isAdmin}
                  onChange={() => toggle(tool.key)}
                />
              </label>
            );
          })}
        </div>
      </div>
    );
  };

  const renderEntity = (entity: TWorkspaceAIEntity) => {
    const readEnabled = enabledMap[readKey(entity.key)] ?? false;
    return (
      <div
        key={entity.key}
        className={cn(
          "flex items-center justify-between gap-4 px-4 py-3",
          isAdmin ? "cursor-pointer" : "cursor-not-allowed opacity-70"
        )}
      >
        <div className="flex flex-col">
          <span className="flex items-center gap-2 text-body-sm-regular text-primary">
            {entity.label}
            {!entity.writable && (
              <span className="bg-subtle rounded px-1.5 py-0.5 text-caption-xs-regular text-tertiary">Read only</span>
            )}
          </span>
          {entity.writable && entity.write_tools.length > 0 && (
            <span className="text-caption-sm-regular text-tertiary">
              {entity.write_tools.length} write action{entity.write_tools.length === 1 ? "" : "s"}
            </span>
          )}
        </div>
        <div className="flex items-center gap-4">
          <label
            className={cn("flex items-center gap-2", isAdmin ? "cursor-pointer" : "cursor-not-allowed")}
            onClick={(event) => event.stopPropagation()}
          >
            <span className="text-caption-sm-regular text-tertiary">Read</span>
            <input
              type="checkbox"
              className="size-4"
              checked={readEnabled}
              disabled={!isAdmin}
              onChange={() => toggle(readKey(entity.key))}
            />
          </label>
          {entity.writable && (
            <label
              className={cn("flex items-center gap-2", isAdmin ? "cursor-pointer" : "cursor-not-allowed")}
              onClick={(event) => event.stopPropagation()}
            >
              <span className="text-caption-sm-regular text-tertiary">Write</span>
              <input
                type="checkbox"
                className="size-4"
                checked={enabledMap[writeKey(entity.key)] ?? false}
                disabled={!isAdmin}
                onChange={() => toggle(writeKey(entity.key))}
              />
            </label>
          )}
        </div>
      </div>
    );
  };

  if (isLoading) return <div className="py-6 text-body-sm-regular text-tertiary">Loading copilot settings…</div>;

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-1">
        <h3 className="text-h6-medium text-primary">Copilot tools</h3>
        <p className="text-body-sm-regular text-tertiary">
          Choose what the copilot is allowed to do in this workspace. A switched-off tool is not offered to the model at
          all. Write actions always ask for your approval before they run.
        </p>
      </div>

      {renderGroup("Read", "Let the copilot look things up before answering.", grouped.read)}
      {renderGroup("Write", "Actions the copilot can propose. Each one still needs your approval.", grouped.write)}
      {renderGroup(
        "Destructive",
        "Off until you turn them on. Archive is reversible; delete is not. Both get a separate red approval card.",
        grouped.destructive
      )}

      <div className="flex flex-col gap-2">
        <div className="flex flex-col gap-1">
          <h3 className="text-h6-medium text-primary">Entities</h3>
          <p className="text-body-sm-regular text-tertiary">
            Choose which kinds of data the copilot may read and, for each, whether it may act on it. Turning read off
            for an entity stops the general look-up tools from returning it; turning write off disables every action
            that changes it. Labels, states, estimates and members are always read-only.
          </p>
        </div>
        <div className="flex flex-col divide-y divide-subtle rounded-md border border-subtle">
          {entities.map(renderEntity)}
        </div>
      </div>

      {searchByMeaningValue && (
        <SearchByMeaningSection
          workspaceSlug={workspaceSlug}
          isAdmin={isAdmin}
          settings={searchByMeaningValue}
          onChanged={setSearchByMeaning}
        />
      )}

      {surfaces && (
        <WorkspaceInlineAISection
          workspaceSlug={workspaceSlug}
          isAdmin={isAdmin}
          surfaces={surfaces}
          explanations={copilotSettings?.surface_explanations ?? {}}
          onSaved={(next) => {
            setLiveSurfaces(next);
            void mutateCopilotSettings();
          }}
        />
      )}

      {safety && (
        <WorkspaceSafetySection
          workspaceSlug={workspaceSlug}
          isAdmin={isAdmin}
          safety={safety}
          onSaved={(next) => {
            setLiveSafety(next);
            void mutateCopilotSettings();
          }}
        />
      )}

      {budgets && (
        <WorkspaceBudgetsSection
          workspaceSlug={workspaceSlug}
          isAdmin={isAdmin}
          budgets={budgets}
          agentBudget={liveAgentBudget ?? copilotSettings?.agent_daily_tokens ?? null}
          onSaved={(next, agentBudget) => {
            setLiveBudgets(next);
            setLiveAgentBudget(agentBudget);
            void mutateCopilotSettings();
          }}
        />
      )}

      <WorkspaceStepTitlesSection
        workspaceSlug={workspaceSlug}
        isAdmin={isAdmin}
        enabled={stepTitles}
        onSaved={(next) => {
          setLiveStepTitles(next);
          void mutateCopilotSettings();
        }}
      />

      {versionHistory && (
        <WorkspaceVersionHistorySection
          workspaceSlug={workspaceSlug}
          isAdmin={isAdmin}
          versionHistory={versionHistory}
          onSaved={(next) => {
            setLiveVersionHistory(next);
            void mutateCopilotSettings();
          }}
        />
      )}

      <WorkspaceAgentsSettings workspaceSlug={workspaceSlug} isAdmin={isAdmin} />

      {isAdmin && (
        <div className="flex flex-col gap-2">
          <div className="flex flex-col gap-1">
            <h3 className="text-h6-medium text-primary">Feedback</h3>
            <p className="text-body-sm-regular text-tertiary">
              How people rate the copilot's answers in this workspace, newest first. Ratings are the signal to measure
              quality before you ship changes.
            </p>
          </div>
          {isFeedbackLoading ? (
            <p className="text-caption-sm-regular text-tertiary">Loading ratings…</p>
          ) : (
            renderFeedback(feedbackData?.feedback ?? [])
          )}
        </div>
      )}

      {isAdmin ? (
        isDirty && (
          <div className="flex items-center gap-2">
            <Button variant="primary" size="md" stretch="auto" label="Save" onClick={handleSave} loading={isSaving} />
            <Button variant="secondary" size="md" stretch="auto" label="Discard" onClick={() => setDraft(null)} />
          </div>
        )
      ) : (
        <p className="text-caption-sm-regular text-tertiary">Only workspace admins can change these settings.</p>
      )}

      <CopilotChangeHistory workspaceSlug={workspaceSlug} />
    </div>
  );
});
