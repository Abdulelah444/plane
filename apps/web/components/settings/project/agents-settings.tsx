/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useState } from "react";
import { observer } from "mobx-react";
import useSWR from "swr";
// plane imports
import { setToast } from "@plane/blocks/toast";
import { useTranslation } from "@plane/i18n";
import { AICopilotService } from "@plane/services";
import type { TProjectAgentSettings } from "@plane/types";
// local imports
import { SettingRow } from "@/components/copilot/agents/agent-setting-row";

const copilotService = new AICopilotService();

type Props = {
  workspaceSlug: string;
  projectId: string;
};

/**
 * Project → AI → Agents: a project admin's own switches.
 *
 * Two decisions, each erring towards less: whether agents work in this project
 * at all, and which shipped agents are allowed here. A project can only narrow
 * what the workspace allows — an agent a workspace admin has switched off is
 * shown as unavailable and cannot be turned on from here.
 */
export const ProjectAgentsSettings = observer(function ProjectAgentsSettings({ workspaceSlug, projectId }: Props) {
  const { t } = useTranslation();
  const key = `PROJECT_AGENT_SETTINGS_${workspaceSlug}_${projectId}`;
  const { data, mutate, isLoading } = useSWR(key, () =>
    copilotService.getProjectAgentSettings(workspaceSlug, projectId)
  );
  const [settings, setSettings] = useState<TProjectAgentSettings | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (data) setSettings(data);
  }, [data]);

  const save = async (update: { enabled?: boolean; disabled?: string[] }) => {
    setBusy(true);
    try {
      const next = await copilotService.updateProjectAgentSettings(workspaceSlug, projectId, update);
      setSettings(next);
      await mutate(next, { revalidate: false });
    } catch (error) {
      setToast({
        type: "error",
        title: t("copilot.agents.error_title"),
        message: (error as { error?: string })?.error ?? t("copilot.agents.error_save"),
      });
    } finally {
      setBusy(false);
    }
  };

  if (isLoading || !settings) {
    return <div className="py-6 text-body-sm-regular text-tertiary">{t("copilot.agents.loading")}</div>;
  }

  const canManage = settings.effective.permissions.can_manage_project_agents;

  return (
    <div className="flex flex-col gap-6" data-testid="project-agents-settings">
      <div className="flex flex-col gap-1">
        <h3 className="text-h6-medium text-primary">{t("copilot.agents.project_title")}</h3>
        <p className="text-body-sm-regular text-tertiary">{t("copilot.agents.project_subtitle")}</p>
      </div>

      <div className="flex flex-col divide-y divide-subtle rounded-md border border-subtle">
        <SettingRow
          label={t("copilot.agents.project_enabled_label")}
          explanation={t("copilot.agents.project_enabled_explanation")}
          checked={settings.enabled}
          disabled={!canManage || busy}
          onChange={(next) => save({ enabled: next })}
          testId="project-agents-enabled"
        />
      </div>

      <div className="flex flex-col gap-2">
        <div className="flex flex-col gap-1">
          <h4 className="text-body-sm-medium text-primary">{t("copilot.agents.project_agents_label")}</h4>
          <p className="text-caption-sm-regular text-tertiary">{t("copilot.agents.project_agents_explanation")}</p>
        </div>
        <div className="flex flex-col divide-y divide-subtle rounded-md border border-subtle">
          {settings.effective.agents.map((agent) => {
            const blockedByWorkspace = agent.workspace_enabled === false;
            return (
              <SettingRow
                key={agent.key}
                label={agent.label}
                explanation={blockedByWorkspace ? t("copilot.agents.project_workspace_blocked") : agent.description}
                // Off in this project, or never offered here at all.
                checked={agent.project_enabled !== false && !blockedByWorkspace}
                disabled={!canManage || busy || blockedByWorkspace}
                onChange={(next) => {
                  const disabled = new Set(settings.disabled);
                  if (next) disabled.delete(agent.key);
                  else disabled.add(agent.key);
                  void save({ disabled: [...disabled] });
                }}
                testId={`project-agents-builtin-${agent.key}`}
              />
            );
          })}
        </div>
      </div>

      {!canManage && <p className="text-caption-sm-regular text-tertiary">{t("copilot.agents.admin_only")}</p>}
    </div>
  );
});
