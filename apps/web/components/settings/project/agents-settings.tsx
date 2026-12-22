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
import type { TProjectAgentSettings, TProjectAgentThresholds } from "@plane/types";
// local imports
import { SettingRow } from "@/components/copilot/agents/agent-setting-row";

const copilotService = new AICopilotService();

type Props = {
  workspaceSlug: string;
  projectId: string;
};

/**
 * How eagerly this project's duplicate guard flags a look-alike, and which
 * fields intake triage proposes (card 50).
 *
 * Both are the project's own thresholds, so they sit next to the project's
 * switches: a noisy project raises the cut-off, a sparse one lowers it, and a
 * team that triages by hand can narrow what the agent suggests. The cut-off is
 * shown as a percentage because "0.82" means nothing to most people.
 */
function DuplicateDetection({
  thresholds,
  canManage,
  onChange,
}: {
  thresholds: TProjectAgentThresholds;
  canManage: boolean;
  onChange: (update: { similarity_cutoff?: number; triage_fields?: string[]; stale_days?: number | null }) => void;
}) {
  const { t } = useTranslation();
  // The slider moves continuously; only its committed value is saved, so
  // dragging fires one request instead of one per pixel.
  const [cutoff, setCutoff] = useState(thresholds.similarity_cutoff);
  // The stale threshold is typed, so it is saved on blur (one save per edit,
  // not one per keystroke) and cleared back to the default when emptied.
  const defaultStaleDays = thresholds.defaults.stale_days ?? 7;
  const staleDays = thresholds.stale_days ?? defaultStaleDays;
  const staleRange = thresholds.stale_days_range ?? { min: 1, max: 365 };
  const [staleInput, setStaleInput] = useState(String(staleDays));

  useEffect(() => {
    setCutoff(thresholds.similarity_cutoff);
  }, [thresholds.similarity_cutoff]);

  useEffect(() => {
    setStaleInput(String(thresholds.stale_days ?? defaultStaleDays));
  }, [thresholds.stale_days, defaultStaleDays]);

  const commitCutoff = () => {
    // Releasing the slider without moving it is not a change worth a request.
    if (Math.abs(cutoff - thresholds.similarity_cutoff) < 0.0001) return;
    onChange({ similarity_cutoff: cutoff });
  };

  const commitStaleDays = () => {
    const trimmed = staleInput.trim();
    if (trimmed === "") {
      // Empty means "use the default": send null so the project drops its own
      // value rather than storing "zero days".
      const current = thresholds.stale_days;
      if (current === null || current === undefined) return;
      onChange({ stale_days: null });
      return;
    }
    const value = Number(trimmed);
    const valid =
      Number.isInteger(value) && value >= staleRange.min && value <= staleRange.max && String(value) === trimmed;
    if (!valid) {
      // Put the saved value back so the field never claims something unsaved.
      setStaleInput(String(thresholds.stale_days ?? defaultStaleDays));
      return;
    }
    if (value === (thresholds.stale_days ?? defaultStaleDays)) return;
    onChange({ stale_days: value });
  };

  const percent = Math.round(cutoff * 100);
  const isDefault = Math.abs(cutoff - thresholds.defaults.similarity_cutoff) < 0.0001;
  const enabledFields = thresholds.triage_fields;

  const toggleField = (field: string, next: boolean) => {
    const fields = new Set(enabledFields);
    if (next) fields.add(field);
    else fields.delete(field);
    onChange({ triage_fields: [...fields] });
  };

  return (
    <div className="flex flex-col gap-2" data-testid="project-agent-thresholds">
      <div className="flex flex-col gap-1">
        <h4 className="text-body-sm-medium text-primary">{t("copilot.agents.thresholds_title")}</h4>
        <p className="text-caption-sm-regular text-tertiary">{t("copilot.agents.thresholds_explanation")}</p>
      </div>

      <div className="flex flex-col gap-3 rounded-md border border-subtle px-4 py-3">
        <div className="flex flex-col gap-1">
          <div className="flex items-center justify-between gap-4">
            <label htmlFor="agent-similarity-cutoff" className="text-body-sm-regular text-primary">
              {t("copilot.agents.thresholds_cutoff_label")}
            </label>
            <span className="text-body-sm-regular text-secondary" data-testid="project-agents-cutoff-value">
              {t("copilot.agents.thresholds_cutoff_value", { percent })}
            </span>
          </div>
          <p className="text-caption-sm-regular text-tertiary">{t("copilot.agents.thresholds_cutoff_explanation")}</p>
        </div>
        <input
          id="agent-similarity-cutoff"
          type="range"
          min={0}
          max={100}
          step={1}
          value={percent}
          disabled={!canManage}
          onChange={(event) => setCutoff(Number(event.target.value) / 100)}
          // Committing on release (not on every step) is one save per drag.
          onMouseUp={commitCutoff}
          onKeyUp={commitCutoff}
          onTouchEnd={commitCutoff}
          className="w-full"
          data-testid="project-agents-cutoff"
        />
        {!isDefault && (
          <button
            type="button"
            className="self-start text-caption-sm-regular text-accent-primary hover:underline disabled:opacity-70"
            disabled={!canManage}
            onClick={() => onChange({ similarity_cutoff: thresholds.defaults.similarity_cutoff })}
            data-testid="project-agents-cutoff-reset"
          >
            {t("copilot.agents.thresholds_cutoff_reset", {
              percent: Math.round(thresholds.defaults.similarity_cutoff * 100),
            })}
          </button>
        )}
      </div>

      <div className="flex flex-col gap-3 rounded-md border border-subtle px-4 py-3" data-testid="project-agents-stale">
        <div className="flex flex-col gap-1">
          <div className="flex items-center justify-between gap-4">
            <label htmlFor="agent-stale-days" className="text-body-sm-regular text-primary">
              {t("copilot.agents.thresholds_stale_label")}
            </label>
            <input
              id="agent-stale-days"
              type="number"
              min={staleRange.min}
              max={staleRange.max}
              step={1}
              className="w-20 rounded-sm border border-subtle bg-layer-1 px-2 py-1 text-body-sm-regular text-primary"
              value={staleInput}
              placeholder={String(defaultStaleDays)}
              disabled={!canManage}
              // Saved on blur: one request per edit, never one per keystroke.
              onChange={(event) => setStaleInput(event.target.value)}
              onBlur={commitStaleDays}
              data-testid="project-agents-stale-input"
            />
          </div>
          {/* What "stale" means, in one sentence: no update, comment or other
              activity for N days, for started work only. */}
          <p className="text-caption-sm-regular text-tertiary" data-testid="project-agents-stale-definition">
            {t("copilot.agents.thresholds_stale_explanation", { days: defaultStaleDays })}
          </p>
        </div>
        {thresholds.stale_days != null && (
          <button
            type="button"
            className="self-start text-caption-sm-regular text-accent-primary hover:underline disabled:opacity-70"
            disabled={!canManage}
            onClick={() => onChange({ stale_days: null })}
            data-testid="project-agents-stale-reset"
          >
            {t("copilot.agents.thresholds_stale_reset", { days: defaultStaleDays })}
          </button>
        )}
      </div>

      <div className="flex flex-col gap-2">
        <div className="flex flex-col gap-1">
          <h4 className="text-body-sm-medium text-primary">{t("copilot.agents.thresholds_fields_label")}</h4>
          <p className="text-caption-sm-regular text-tertiary">{t("copilot.agents.thresholds_fields_explanation")}</p>
        </div>
        <div className="flex flex-col divide-y divide-subtle rounded-md border border-subtle">
          {thresholds.triage_field_choices.map((field) => (
            <SettingRow
              key={field}
              label={t(`copilot.agents.triage_field_${field}`)}
              explanation={t(`copilot.agents.triage_field_${field}_explanation`)}
              checked={enabledFields.includes(field)}
              disabled={!canManage}
              onChange={(next) => toggleField(field, next)}
              testId={`project-agents-field-${field}`}
            />
          ))}
        </div>
      </div>
    </div>
  );
}

/**
 * Project → AI → Agents: a project admin's own switches.
 *
 * Three decisions, each erring towards less: whether agents work in this project
 * at all, which shipped agents are allowed here, and — for intake triage and the
 * duplicate guard — how similar two items must be before they count as the same
 * and which fields triage proposes. The stale threshold is a project-wide
 * number: started work with no update, comment or other activity for that many
 * days is what the stale-work sweep (and the digest's "not moving" list)
 * reports. A project can only narrow what the
 * workspace allows — an agent a workspace admin has switched off is shown as
 * unavailable and cannot be turned on from here.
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

  const save = async (update: {
    enabled?: boolean;
    disabled?: string[];
    similarity_cutoff?: number;
    triage_fields?: string[];
    stale_days?: number | null;
    copilot_enabled?: boolean;
    indexed?: boolean;
  }) => {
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
          label={t("copilot.agents.project_copilot_label")}
          explanation={t("copilot.agents.project_copilot_explanation")}
          checked={settings.copilot_enabled !== false}
          disabled={!canManage || busy}
          onChange={(next) => save({ copilot_enabled: next })}
          testId="project-copilot-enabled"
        />
        <SettingRow
          label={t("copilot.agents.project_index_label")}
          explanation={t("copilot.agents.project_index_explanation")}
          checked={settings.indexed !== false}
          disabled={!canManage || busy}
          onChange={(next) => save({ indexed: next })}
          testId="project-copilot-indexed"
        />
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

      {settings.thresholds && (
        <DuplicateDetection
          thresholds={settings.thresholds}
          canManage={canManage && !busy}
          onChange={(update) => save(update)}
        />
      )}
    </div>
  );
});
