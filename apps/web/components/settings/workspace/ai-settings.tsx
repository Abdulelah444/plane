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
import type { TAICopilotFeedback, TWorkspaceAIEntity, TWorkspaceAITool } from "@plane/types";
import { cn } from "@plane/utils";
// local imports
import { CopilotChangeHistory } from "./copilot-change-history";

const copilotService = new AICopilotService();

type Props = {
  workspaceSlug: string;
  isAdmin: boolean;
};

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

  // Admins also see every copilot rating. Fetch only when admin, so members
  // never pay (or see) the feedback surface.
  const feedbackKey = `WORKSPACE_COPILOT_FEEDBACK_${workspaceSlug}`;
  const { data: feedbackData, isLoading: isFeedbackLoading } = useSWR(isAdmin ? feedbackKey : null, () =>
    copilotService.getCopilotFeedback(workspaceSlug)
  );

  const tools = useMemo(() => data?.tools ?? [], [data]);
  const entities = useMemo(() => data?.entities ?? [], [data]);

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
