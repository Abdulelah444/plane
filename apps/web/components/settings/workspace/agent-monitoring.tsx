/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import { observer } from "mobx-react";
import useSWR from "swr";
// plane imports
import { useTranslation } from "@plane/i18n";
import { AICopilotService } from "@plane/services";
import type { TCopilotAgentMonitor, TCopilotAgentMonitorRow } from "@plane/types";

const copilotService = new AICopilotService();

type Props = {
  workspaceSlug: string;
};

const percent = (value: number | null) => (value === null ? "—" : `${Math.round(value * 100)}%`);

const number = (value: number) => value.toLocaleString();

/**
 * Workspace → AI → Agents → Monitoring: what the agents did, and what they cost.
 *
 * The admin's answer to "are these agents worth leaving on": per rule, how many
 * runs, how many failed, how many tokens, and how often people approve what the
 * rule suggests. The rules people reject most are listed first, with a Pause
 * button, because that is the action a noisy rule needs. A rule that paused
 * itself (budget, repeated failures) shows its reason here too.
 */
export const AgentMonitoringPanel = observer(function AgentMonitoringPanel({ workspaceSlug }: Props) {
  const { t } = useTranslation();
  const [pausing, setPausing] = useState<string | null>(null);
  const key = `WORKSPACE_AGENT_MONITORING_${workspaceSlug}`;
  const { data, mutate, isLoading } = useSWR<TCopilotAgentMonitor>(key, () =>
    copilotService.getAgentMonitoring(workspaceSlug)
  );

  const pause = async (row: TCopilotAgentMonitorRow) => {
    setPausing(row.rule_id);
    try {
      await copilotService.updateCopilotAgentRule(workspaceSlug, row.rule_id, { pause: true });
      await mutate();
    } finally {
      setPausing(null);
    }
  };

  if (isLoading || !data) {
    return <div className="py-4 text-body-sm-regular text-tertiary">{t("copilot.agents.monitoring_loading")}</div>;
  }

  const budget = data.budget.daily_tokens;
  const budgetShare = budget ? Math.min(1, data.budget.tokens_today / budget) : null;

  return (
    <div className="flex flex-col gap-4" data-testid="agent-monitoring">
      <div className="flex flex-col gap-1">
        <h4 className="text-body-sm-medium text-primary">{t("copilot.agents.monitoring_title")}</h4>
        <p className="text-caption-sm-regular text-tertiary">{t("copilot.agents.monitoring_explanation")}</p>
      </div>

      <div className="grid grid-cols-2 gap-3 md:grid-cols-4" data-testid="agent-monitoring-totals">
        <Stat label={t("copilot.agents.monitoring_runs")} value={number(data.totals.runs)} />
        <Stat
          label={t("copilot.agents.monitoring_failed")}
          value={number(data.totals.failed)}
          tone={data.totals.failed > 0 ? "warning" : undefined}
        />
        <Stat label={t("copilot.agents.monitoring_tokens")} value={number(data.totals.tokens)} />
        <Stat label={t("copilot.agents.monitoring_acceptance")} value={percent(data.totals.acceptance_rate)} />
      </div>

      <div className="flex flex-col gap-1 text-caption-sm-regular text-tertiary">
        <span data-testid="agent-monitoring-budget">
          {budget === null
            ? t("copilot.agents.monitoring_budget_unset")
            : t("copilot.agents.monitoring_budget", {
                used: number(data.budget.tokens_today),
                limit: number(budget),
              })}
        </span>
        {budgetShare !== null && (
          <div className="h-1 w-full max-w-80 rounded-full bg-layer-2">
            <div
              className="h-1 rounded-full bg-accent-primary"
              style={{ width: `${Math.round(budgetShare * 100)}%` }}
              data-testid="agent-monitoring-budget-bar"
            />
          </div>
        )}
      </div>

      {data.paused.length > 0 && (
        <div
          className="flex flex-col divide-y divide-subtle rounded-md border border-subtle"
          data-testid="agent-monitoring-paused"
        >
          {data.paused.map((rule) => (
            <div key={rule.rule_id} className="flex flex-col gap-1 px-4 py-3">
              <span className="text-body-sm-regular text-primary">{rule.name}</span>
              <span className="text-caption-sm-regular text-tertiary">{rule.paused_reason}</span>
            </div>
          ))}
        </div>
      )}

      <div className="overflow-x-auto rounded-md border border-subtle">
        <table className="w-full text-left text-body-sm-regular" data-testid="agent-monitoring-rules">
          <thead className="text-caption-sm-regular text-tertiary">
            <tr className="border-b border-subtle">
              <th className="font-normal px-3 py-2">{t("copilot.agents.monitoring_rule")}</th>
              <th className="font-normal px-3 py-2">{t("copilot.agents.monitoring_runs")}</th>
              <th className="font-normal px-3 py-2">{t("copilot.agents.monitoring_failed")}</th>
              <th className="font-normal px-3 py-2">{t("copilot.agents.monitoring_tokens")}</th>
              <th className="font-normal px-3 py-2">{t("copilot.agents.monitoring_suggestions")}</th>
              <th className="font-normal px-3 py-2">{t("copilot.agents.monitoring_acceptance")}</th>
              <th className="font-normal px-3 py-2" />
            </tr>
          </thead>
          <tbody>
            {data.rules.length === 0 && (
              <tr>
                <td className="px-3 py-3 text-tertiary" colSpan={7}>
                  {t("copilot.agents.monitoring_empty")}
                </td>
              </tr>
            )}
            {data.rules.map((row) => (
              <tr
                key={row.rule_id}
                className="border-b border-subtle last:border-b-0"
                data-testid={`agent-monitoring-${row.rule_id}`}
              >
                <td className="px-3 py-2 text-primary">{row.name}</td>
                <td className="px-3 py-2 text-secondary">{number(row.runs)}</td>
                <td className="px-3 py-2 text-secondary">{number(row.failed)}</td>
                <td className="px-3 py-2 text-secondary">{number(row.tokens)}</td>
                <td className="px-3 py-2 text-secondary">
                  {number(row.suggestions)} ({number(row.accepted)}/{number(row.rejected)})
                </td>
                <td className="px-3 py-2 text-secondary">{percent(row.acceptance_rate)}</td>
                <td className="px-3 py-2 text-right">
                  {row.enabled && (
                    <button
                      type="button"
                      className="text-caption-sm-regular text-danger-primary hover:underline disabled:opacity-50"
                      disabled={pausing === row.rule_id}
                      onClick={() => void pause(row)}
                      data-testid={`agent-monitoring-pause-${row.rule_id}`}
                    >
                      {t("copilot.agents.monitoring_pause")}
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {data.top_rejected.length > 0 && (
        <div className="flex flex-col gap-1">
          <span className="text-body-sm-medium text-primary">{t("copilot.agents.monitoring_top_rejected")}</span>
          <span className="text-caption-sm-regular text-tertiary">
            {t("copilot.agents.monitoring_top_rejected_explanation")}
          </span>
          <ul className="flex flex-col gap-1" data-testid="agent-monitoring-top-rejected">
            {data.top_rejected.map((rule) => (
              <li key={rule.rule_id} className="text-caption-sm-regular text-secondary">
                {t("copilot.agents.monitoring_rejected_row", {
                  name: rule.name,
                  rejected: number(rule.rejected),
                  accepted: number(rule.accepted),
                })}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
});

const Stat = ({ label, value, tone }: { label: string; value: string; tone?: "warning" }) => (
  <div className="flex flex-col rounded-md border border-subtle px-3 py-2">
    <span className="text-caption-sm-regular text-tertiary">{label}</span>
    <span
      className={tone === "warning" ? "text-body-md-medium text-danger-primary" : "text-body-md-medium text-primary"}
    >
      {value}
    </span>
  </div>
);
