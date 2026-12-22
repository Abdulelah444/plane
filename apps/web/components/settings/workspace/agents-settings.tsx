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
import { AgentMonitoringPanel } from "./agent-monitoring";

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
      // Throwing the switch off stops runs already waiting or in progress; say
      // so, because "nothing will run" is only half of what happens.
      const stopped = next.runs_stopped ?? 0;
      if (update.agents_enabled === false && stopped > 0) {
        setToast({
          type: "success",
          title: t("copilot.agents.master_label"),
          message: t("copilot.agents.kill_switch_stopped", { count: stopped }),
        });
      }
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

  // The daily agent budget and the failure limit are numbers, not switches, so
  // they are saved when the field loses focus (a keystroke would save "5" on the
  // way to "500").
  const saveNumber = (field: "agent_daily_tokens" | "agent_max_consecutive_failures", raw: string) => {
    if (!isAdmin || busy) return;
    const limit =
      field === "agent_daily_tokens" ? settings.max_agent_daily_tokens : settings.max_consecutive_failures_limit;
    const trimmed = raw.trim();
    if (trimmed === "") {
      if (field === "agent_daily_tokens" && settings.agent_daily_tokens !== null)
        void save({ agent_daily_tokens: null });
      return;
    }
    const value = Number(trimmed);
    if (!Number.isInteger(value) || value < 0 || (limit !== undefined && value > limit)) return;
    if (field === "agent_daily_tokens" && value < 1) return;
    if (settings[field] === value) return;
    void save({ [field]: value });
  };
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
        <div className="flex flex-col gap-2 px-4 py-3" data-testid="agents-budget">
          <span className="text-body-sm-regular text-primary">{t("copilot.agents.spend_title")}</span>
          <span className="text-caption-sm-regular text-tertiary">{t("copilot.agents.spend_explanation")}</span>
          <div className="flex flex-wrap items-center gap-4">
            <label className="flex items-center gap-2 text-body-sm-regular text-secondary">
              <span>{t("copilot.agents.budget_label")}</span>
              <input
                type="number"
                min={1}
                max={settings.max_agent_daily_tokens}
                className="w-32 rounded-sm border border-subtle bg-layer-1 px-2 py-1 text-body-sm-regular text-primary"
                defaultValue={settings.agent_daily_tokens ?? ""}
                placeholder={t("copilot.agents.budget_placeholder")}
                disabled={!isAdmin || busy}
                onBlur={(event) => saveNumber("agent_daily_tokens", event.currentTarget.value)}
                data-testid="agents-budget-input"
              />
            </label>
            <label className="flex items-center gap-2 text-body-sm-regular text-secondary">
              <span>{t("copilot.agents.failures_label")}</span>
              <input
                type="number"
                min={0}
                max={settings.max_consecutive_failures_limit}
                className="w-20 rounded-sm border border-subtle bg-layer-1 px-2 py-1 text-body-sm-regular text-primary"
                defaultValue={settings.agent_max_consecutive_failures}
                disabled={!isAdmin || busy}
                onBlur={(event) => saveNumber("agent_max_consecutive_failures", event.currentTarget.value)}
                data-testid="agents-failures-input"
              />
            </label>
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

      <AgentMonitoringPanel workspaceSlug={workspaceSlug} />

      {!isAdmin && <p className="text-caption-sm-regular text-tertiary">{t("copilot.agents.admin_only")}</p>}

      <p className="text-caption-sm-regular text-tertiary">{t("copilot.agents.workspace_footer")}</p>
    </div>
  );
});
