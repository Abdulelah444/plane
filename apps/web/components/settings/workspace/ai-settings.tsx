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
import { setToast } from "@plane/blocks/toast";
import { AICopilotService } from "@plane/services";
import { cn } from "@plane/utils";

const copilotService = new AICopilotService();

type TTool = {
  key: string;
  label: string;
  kind: "read" | "write" | "destructive";
  enabled: boolean;
};

type Props = {
  workspaceSlug: string;
  isAdmin: boolean;
};

/**
 * Workspace-level copilot tool permissions.
 *
 * A disabled tool is removed from the tool list the model is given, so the
 * copilot does not attempt it at all — rather than failing after the fact.
 */
export const WorkspaceAISettingsForm = observer(function WorkspaceAISettingsForm(props: Props) {
  const { workspaceSlug, isAdmin } = props;
  const settingsKey = `WORKSPACE_AI_SETTINGS_${workspaceSlug}`;
  const { data, mutate, isLoading } = useSWR(settingsKey, () => copilotService.getWorkspaceAISettings(workspaceSlug));

  const [draft, setDraft] = useState<Record<string, boolean> | null>(null);
  const [isSaving, setIsSaving] = useState(false);

  const tools = useMemo(() => data?.tools ?? [], [data]);
  // Edits are local until saved, so toggling off and on again is free.
  const enabledMap = useMemo(() => {
    if (draft) return draft;
    return Object.fromEntries(tools.map((tool) => [tool.key, tool.enabled]));
  }, [draft, tools]);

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
      const base = previous ?? Object.fromEntries(tools.map((tool) => [tool.key, tool.enabled]));
      return { ...base, [key]: !base[key] };
    });
  };

  const handleSave = async () => {
    setIsSaving(true);
    try {
      const enabledTools = Object.entries(enabledMap)
        .filter(([, enabled]) => enabled)
        .map(([key]) => key);
      const result = await copilotService.updateWorkspaceAISettings(workspaceSlug, { enabled_tools: enabledTools });
      await mutate(result, { revalidate: false });
      setDraft(null);
      setToast({ type: "success", title: "Saved", message: "Copilot tools updated." });
    } catch {
      setToast({ type: "error", title: "Error", message: "Could not save the tool settings." });
    } finally {
      setIsSaving(false);
    }
  };

  const renderGroup = (title: string, description: string, items: TTool[]) => {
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
    </div>
  );
});
