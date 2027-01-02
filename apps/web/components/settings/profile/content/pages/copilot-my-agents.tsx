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
import type { TCopilotAgentRule, TCopilotAgentRunNow, TCopilotMyAgentsSettings } from "@plane/types";
// hooks
import { useWorkspace } from "@/hooks/store/use-workspace";
// local imports
import { AgentsOffBanner, SettingRow } from "@/components/copilot/agents/agent-setting-row";
import { AgentRuleCard } from "@/components/copilot/agents/agent-rule-card";
import { CopilotReadyAgents } from "./copilot-ready-agents";

const copilotService = new AICopilotService();

/**
 * Personal → Copilot → "My agents": what one person decides for themselves.
 *
 * Turning suggest-only agents on or off, when a digest should arrive, and where
 * it should go. All three are stored per person, so they follow the user between
 * devices, and none of them can widen what the workspace allows — if an admin
 * has switched agents off, the banner says so rather than leaving the switches
 * looking like they do something.
 *
 * Below the switches: the agents this person added, each as a card they can
 * pause, test with "Run now" or delete. Before this there was no list at all.
 */
export const CopilotMyAgentsSettings = observer(function CopilotMyAgentsSettings() {
  const { t } = useTranslation();
  const { currentWorkspace } = useWorkspace();
  const slug = currentWorkspace?.slug;
  const key = slug ? `COPILOT_MY_AGENTS_${slug}` : null;
  const { data, mutate, isLoading } = useSWR(key, () => copilotService.getMyAgentsSettings(slug as string));
  const rulesKey = slug ? `COPILOT_MY_AGENT_RULES_${slug}` : null;
  const { data: rulesData, mutate: mutateRules } = useSWR(rulesKey, () =>
    copilotService.listCopilotAgentRules(slug as string)
  );
  const [settings, setSettings] = useState<TCopilotMyAgentsSettings | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (data) setSettings(data);
  }, [data]);

  const save = async (update: Record<string, unknown>) => {
    if (!slug) return;
    setBusy(true);
    try {
      const next = await copilotService.updateMyAgentsSettings(slug, update);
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

  if (!slug) return null;
  if (isLoading || !settings) {
    return <div className="py-6 text-body-sm-regular text-tertiary">{t("copilot.agents.loading")}</div>;
  }

  // An admin's list also holds the workspace's shared agents; "mine" is only
  // the personal ones.
  const myRules = (rulesData?.rules ?? []).filter((rule) => rule.kind === "personal");

  const reportError = (error: unknown) =>
    setToast({
      type: "error",
      title: t("copilot.agents.error_title"),
      message: (error as { error?: string })?.error ?? t("copilot.agents.error_save"),
    });

  const setPaused = async (rule: TCopilotAgentRule, paused: boolean) => {
    try {
      await copilotService.updateCopilotAgentRule(slug, rule.id, { pause: paused });
      await mutateRules();
    } catch (error) {
      reportError(error);
    }
  };

  const removeRule = async (rule: TCopilotAgentRule) => {
    if (!window.confirm(t("copilot.agents.mine_delete_confirm", { name: rule.name }))) return;
    try {
      await copilotService.deleteCopilotAgentRule(slug, rule.id);
      await mutateRules();
    } catch (error) {
      reportError(error);
    }
  };

  const runNow = (rule: TCopilotAgentRule): Promise<TCopilotAgentRunNow> =>
    copilotService.runCopilotAgentNow(slug, rule.id);

  return (
    <div className="flex flex-col gap-2" data-testid="my-agents-settings">
      <div className="flex flex-col gap-1">
        <h3 className="text-h6-medium text-primary">{t("copilot.agents.mine_title")}</h3>
        <p className="text-body-sm-regular text-tertiary">{t("copilot.agents.mine_subtitle")}</p>
      </div>

      {settings.workspace_agents_enabled === false && <AgentsOffBanner />}

      <div className="flex flex-col divide-y divide-subtle rounded-md border border-subtle">
        <SettingRow
          label={t("copilot.agents.mine_enabled_label")}
          explanation={t("copilot.agents.mine_enabled_explanation")}
          checked={settings.suggest_only_agents}
          disabled={busy}
          onChange={(next) => save({ agents_enabled: next })}
          testId="my-agents-enabled"
        />

        <div className="flex flex-col gap-2 px-4 py-3">
          <label className="flex flex-col gap-0.5" htmlFor="my-agents-digest-time">
            <span className="text-body-sm-regular text-primary">{t("copilot.agents.mine_digest_time_label")}</span>
            <span className="text-caption-sm-regular text-tertiary">
              {t("copilot.agents.mine_digest_time_explanation")}
            </span>
          </label>
          <input
            id="my-agents-digest-time"
            type="time"
            className="w-32 rounded-md border border-subtle px-2 py-1 text-body-sm-regular"
            value={settings.digest_time}
            disabled={busy}
            onChange={(event) => save({ digest_time: event.target.value })}
            data-testid="my-agents-digest-time"
          />
        </div>

        <div className="flex flex-col gap-2 px-4 py-3">
          <label className="flex flex-col gap-0.5">
            <span className="text-body-sm-regular text-primary">{t("copilot.agents.mine_delivery_label")}</span>
            <span className="text-caption-sm-regular text-tertiary">
              {t("copilot.agents.mine_delivery_explanation")}
            </span>
          </label>
          <select
            id="my-agents-delivery"
            className="w-56 rounded-md border border-subtle px-2 py-1 text-body-sm-regular"
            value={settings.digest_delivery}
            disabled={busy}
            onChange={(event) => save({ digest_delivery: event.target.value })}
            data-testid="my-agents-delivery"
          >
            <option value="inbox">{t("copilot.agents.delivery_inbox")}</option>
            <option value="notification">{t("copilot.agents.delivery_notification")}</option>
            <option value="email">{t("copilot.agents.delivery_email")}</option>
          </select>
        </div>
      </div>

      <div className="flex flex-col gap-2" data-testid="my-agents-list">
        <h4 className="text-body-sm-medium text-primary">{t("copilot.agents.mine_list_title")}</h4>
        {rulesData && myRules.length === 0 && (
          <p className="text-caption-sm-regular text-tertiary">{t("copilot.agents.mine_list_empty")}</p>
        )}
        <div className="flex flex-col gap-3">
          {myRules.map((rule) => (
            <AgentRuleCard
              key={rule.id}
              rule={rule}
              canEdit
              onPause={setPaused}
              onDelete={removeRule}
              onRunNow={runNow}
            />
          ))}
        </div>
      </div>

      {settings.workspace_agents_enabled === false && (
        <p className="text-caption-sm-regular text-tertiary">{t("copilot.agents.mine_workspace_off")}</p>
      )}

      {/* Behind a section of its own, so the person touches it before an agent
          exists here; it renders nothing when they may not add one. */}
      <CopilotReadyAgents workspaceSlug={slug} />
    </div>
  );
});
