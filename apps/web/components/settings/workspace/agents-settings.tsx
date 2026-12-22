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
import type { TWorkspaceAgentSettings } from "@plane/types";
// local imports
import { SettingRow } from "@/components/copilot/agents/agent-setting-row";

const copilotService = new AICopilotService();

type Props = {
  workspaceSlug: string;
  isAdmin: boolean;
};

/**
 * Workspace → AI → Agents: the four decisions only an admin makes.
 *
 * The master switch is also the kill switch — turning it off pauses every
 * agent's next run at once. Then: who may approve what an agent suggests,
 * whether members may write their own agents, and which shipped agents the
 * workspace offers. Each is saved on its own the moment it changes, so nothing
 * is left half-applied.
 */
export const WorkspaceAgentsSettings = observer(function WorkspaceAgentsSettings({ workspaceSlug, isAdmin }: Props) {
  const { t } = useTranslation();
  const key = `WORKSPACE_AGENT_SETTINGS_${workspaceSlug}`;
  const { data, mutate, isLoading } = useSWR(key, () => copilotService.getWorkspaceAgentSettings(workspaceSlug));
  const [settings, setSettings] = useState<TWorkspaceAgentSettings | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (data) setSettings(data);
  }, [data]);

  const save = async (update: Record<string, unknown>) => {
    setBusy(true);
    try {
      const next = await copilotService.updateWorkspaceAgentSettings(workspaceSlug, update);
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

  const offered = settings.builtins.filter((agent) => agent.enabled).map((agent) => agent.key);
  const toggleBuiltin = (builtinKey: string, on: boolean) => {
    const next = new Set(offered);
    if (on) next.add(builtinKey);
    else next.delete(builtinKey);
    void save({ builtins: [...next] });
  };

  return (
    <div className="flex flex-col gap-6" data-testid="workspace-agents-settings">
      <div className="flex flex-col gap-1">
        <h3 className="text-h6-medium text-primary">{t("copilot.agents.workspace_title")}</h3>
        <p className="text-body-sm-regular text-tertiary">{t("copilot.agents.workspace_subtitle")}</p>
      </div>

      <div className="flex flex-col divide-y divide-subtle rounded-md border border-subtle">
        <SettingRow
          label={t("copilot.agents.master_label")}
          explanation={t("copilot.agents.master_explanation")}
          checked={settings.agents_enabled}
          disabled={!isAdmin || busy}
          onChange={(next) => save({ agents_enabled: next })}
          testId="agents-master-switch"
        />
        <SettingRow
          label={t("copilot.agents.members_rules_label")}
          explanation={t("copilot.agents.members_explanation")}
          checked={settings.members_can_create_rules}
          disabled={!isAdmin || busy}
          onChange={(next) => save({ members_can_create_rules: next })}
          testId="agents-members-rules"
        />
        <div className="flex flex-col gap-2 px-4 py-3">
          <span className="text-body-sm-regular text-primary">{t("copilot.agents.approvers_label")}</span>
          <span className="text-caption-sm-regular text-tertiary">{t("copilot.agents.approvers_explanation")}</span>
          <div className="flex flex-col gap-1">
            {(
              [
                { value: "admins_only", label: t("copilot.agents.approvers_admins_only") },
                { value: "admins_and_members", label: t("copilot.agents.approvers_admins_and_members") },
              ] as const
            ).map((option) => (
              <label key={option.value} className="flex items-center gap-2">
                <input
                  type="radio"
                  name="agent-approval-policy"
                  className="size-4"
                  checked={settings.agent_approval_policy === option.value}
                  disabled={!isAdmin || busy}
                  onChange={() => save({ agent_approval_policy: option.value })}
                  data-testid={`agents-policy-${option.value}`}
                />
                <span className="text-body-sm-regular text-secondary">{option.label}</span>
              </label>
            ))}
          </div>
        </div>
      </div>

      <div className="flex flex-col gap-2">
        <div className="flex flex-col gap-1">
          <h4 className="text-body-sm-medium text-primary">{t("copilot.agents.available_title")}</h4>
          <p className="text-caption-sm-regular text-tertiary">{t("copilot.agents.available_explanation")}</p>
        </div>
        <div className="flex flex-col divide-y divide-subtle rounded-md border border-subtle">
          {settings.builtins.map((agent) => (
            <SettingRow
              key={agent.key}
              label={agent.label}
              explanation={agent.description}
              checked={agent.enabled}
              disabled={!isAdmin || busy}
              onChange={(next) => toggleBuiltin(agent.key, next)}
              testId={`agents-builtin-${agent.key}`}
            />
          ))}
        </div>
      </div>

      {!isAdmin && <p className="text-caption-sm-regular text-tertiary">{t("copilot.agents.admin_only")}</p>}

      <p className="text-caption-sm-regular text-tertiary">{t("copilot.agents.workspace_footer")}</p>
    </div>
  );
});
