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
import { useTranslation } from "@plane/i18n";
import { AICopilotService } from "@plane/services";
import type { TCopilotBudgets, TCopilotSafetySettings, TVersionHistorySettings } from "@plane/types";
// local imports

const copilotService = new AICopilotService();

/** A budget box shows 0 for "no limit" (the API stores null for it). */
const budgetAsNumber = (raw: number | null) => (typeof raw === "number" ? raw : 0);

type Props = {
  workspaceSlug: string;
  isAdmin: boolean;
};

/**
 * The plain-language name of each inline surface, in a stable display order.
 *
 * The keys match the server's surface list; a surface the server does not send
 * is simply not shown, so adding one server-side needs no change here.
 */
const SURFACE_LABELS: Record<string, string> = {
  rich_results: "Cards and charts in chat",
  sources: "Sources under an answer",
  insert_into_page: "Insert an answer into a page",
  inline_entries: "Ask copilot buttons on screens",
  comments: "Helping write comments",
  create_form: "Suggestions on the new-item form",
  chat_slash: "At-mentions and slash commands",
};

const SURFACE_ORDER = Object.keys(SURFACE_LABELS);

/** The workspace admin's inline-AI switches: one per place the copilot writes. */
export const WorkspaceInlineAISection = observer(function WorkspaceInlineAISection({
  workspaceSlug,
  isAdmin,
  surfaces,
  explanations,
  onSaved,
}: Props & {
  surfaces: Record<string, boolean>;
  explanations: Record<string, string>;
  onSaved: (next: Record<string, boolean>) => void;
}) {
  const [draft, setDraft] = useState<Record<string, boolean> | null>(null);
  const [isSaving, setIsSaving] = useState(false);

  const value = useMemo(() => draft ?? surfaces, [draft, surfaces]);
  const ordered = useMemo(
    () => [
      ...SURFACE_ORDER.filter((key) => key in surfaces),
      ...Object.keys(surfaces).filter((key) => !(key in SURFACE_LABELS)),
    ],
    [surfaces]
  );

  const save = async () => {
    if (draft === null) return;
    setIsSaving(true);
    try {
      const response = await copilotService.updateWorkspaceAgentSettings(workspaceSlug, { surfaces: draft });
      onSaved(response?.surfaces ?? { ...surfaces, ...draft });
      setDraft(null);
      setToast({ type: "success", title: "Saved", message: "Inline AI settings updated." });
    } catch {
      setToast({ type: "error", title: "Error", message: "Could not save the inline AI settings." });
    } finally {
      setIsSaving(false);
    }
  };

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-col gap-1">
        <h3 className="text-h6-medium text-primary">Inline AI</h3>
        <p className="text-body-sm-regular text-tertiary">
          Choose where the copilot may help people write. Switching one off here turns it off for everyone in this
          workspace; each person can also turn a place off for themselves, but nobody can turn on one you switched off.
        </p>
      </div>
      <div className="flex flex-col divide-y divide-subtle rounded-md border border-subtle">
        {ordered.map((key) => {
          const on = value[key] !== false;
          return (
            <label
              key={key}
              className="flex cursor-pointer items-start justify-between gap-4 px-3 py-2.5"
              data-testid={`surface-row-${key}`}
            >
              <span className="flex flex-col">
                <span className="text-body-sm-medium text-primary">{SURFACE_LABELS[key] ?? key}</span>
                {explanations[key] && (
                  <span className="text-caption-sm-regular text-tertiary">{explanations[key]}</span>
                )}
              </span>
              <input
                type="checkbox"
                className="mt-1"
                checked={on}
                disabled={!isAdmin || isSaving}
                aria-label={SURFACE_LABELS[key] ?? key}
                onChange={() => setDraft((previous) => ({ ...(previous ?? surfaces), [key]: !on }))}
              />
            </label>
          );
        })}
      </div>
      {isAdmin && draft !== null && (
        <div className="flex items-center gap-2">
          <Button
            size="sm"
            stretch="auto"
            variant="primary"
            onClick={save}
            disabled={isSaving}
            loading={isSaving}
            label="Save inline AI"
          />
          <Button
            size="sm"
            stretch="auto"
            variant="secondary"
            onClick={() => setDraft(null)}
            disabled={isSaving}
            label="Cancel"
          />
        </div>
      )}
    </div>
  );
});

/** A whole-number field that treats an empty box as "not set". */
const NumberField = function NumberField(props: {
  label: string;
  hint: string;
  value: number;
  min: number;
  max: number;
  onChange: (value: number) => void;
  testId: string;
}) {
  const { label, hint, value, min, max, onChange, testId } = props;
  return (
    <label className="flex flex-col gap-1">
      <span className="text-body-sm-medium text-primary">{label}</span>
      <span className="text-caption-sm-regular text-tertiary">{hint}</span>
      <input
        type="number"
        min={min}
        max={max}
        value={Number.isFinite(value) ? value : ""}
        data-testid={testId}
        onChange={(event) => {
          const parsed = Number.parseInt(event.target.value, 10);
          // A cleared box falls back to the smallest allowed value rather than
          // to 0, which would refuse every change.
          onChange(Number.isFinite(parsed) ? parsed : min);
        }}
        className="w-32 rounded border border-subtle bg-surface-1 px-2 py-1 text-body-sm-regular text-primary"
      />
    </label>
  );
};

/**
 * The workspace admin's safety rails: when a big change becomes one plan to
 * approve, and the hard cap on how many items one change may touch.
 */
export const WorkspaceSafetySection = observer(function WorkspaceSafetySection({
  workspaceSlug,
  isAdmin,
  safety,
  onSaved,
}: Props & { safety: TCopilotSafetySettings; onSaved: (next: TCopilotSafetySettings) => void }) {
  const [draft, setDraft] = useState<TCopilotSafetySettings | null>(null);
  const [isSaving, setIsSaving] = useState(false);

  const value = draft ?? safety;
  const set = (key: keyof TCopilotSafetySettings, next: number) =>
    setDraft((previous) => ({ ...(previous ?? safety), [key]: next }));

  const save = async () => {
    if (draft === null) return;
    setIsSaving(true);
    try {
      const response = await copilotService.updateWorkspaceAgentSettings(workspaceSlug, {
        safety: {
          plan_threshold_cards: draft.plan_threshold_cards,
          plan_threshold_items: draft.plan_threshold_items,
          max_items_per_change: draft.max_items_per_change,
        },
      });
      onSaved(response?.safety ?? draft);
      setDraft(null);
      setToast({ type: "success", title: "Saved", message: "Safety settings updated." });
    } catch {
      setToast({ type: "error", title: "Error", message: "Could not save the safety settings." });
    } finally {
      setIsSaving(false);
    }
  };

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-col gap-1">
        <h3 className="text-h6-medium text-primary">Big changes</h3>
        <p className="text-body-sm-regular text-tertiary">
          What counts as a big change, and the most one request may touch. A big change is shown as one plan with a
          single approval instead of many separate cards.
        </p>
      </div>
      <div className="flex flex-wrap items-start gap-6">
        <NumberField
          label="Cards that make a plan"
          hint={`${safety.defaults.plan_threshold_cards} by default.`}
          value={value.plan_threshold_cards}
          min={1}
          max={100}
          onChange={(next) => set("plan_threshold_cards", next)}
          testId="safety-plan-cards"
        />
        <NumberField
          label="Items that make a plan"
          hint={`${safety.defaults.plan_threshold_items} by default, even when there are few cards.`}
          value={value.plan_threshold_items}
          min={1}
          max={100000}
          onChange={(next) => set("plan_threshold_items", next)}
          testId="safety-plan-items"
        />
        <NumberField
          label="Most items in one change"
          hint={`${safety.defaults.max_items_per_change} by default. A change touching more is refused.`}
          value={value.max_items_per_change}
          min={1}
          max={100000}
          onChange={(next) => set("max_items_per_change", next)}
          testId="safety-max-items"
        />
      </div>
      {isAdmin && draft !== null && (
        <div className="flex items-center gap-2">
          <Button
            size="sm"
            stretch="auto"
            variant="primary"
            onClick={save}
            disabled={isSaving}
            loading={isSaving}
            label="Save safety"
          />
          <Button
            size="sm"
            stretch="auto"
            variant="secondary"
            onClick={() => setDraft(null)}
            disabled={isSaving}
            label="Cancel"
          />
        </div>
      )}
    </div>
  );
});

/**
 * The workspace admin's daily token caps: the whole workspace, each person,
 * and (on its own ceiling) the background agents. One section, one save.
 */
export const WorkspaceBudgetsSection = observer(function WorkspaceBudgetsSection({
  workspaceSlug,
  isAdmin,
  budgets,
  agentBudget = null,
  onSaved,
}: Props & {
  budgets: TCopilotBudgets;
  /** The separate daily ceiling for background agents (``null`` = no ceiling). */
  agentBudget?: number | null;
  onSaved: (next: TCopilotBudgets, agentBudget: number | null) => void;
}) {
  const { t } = useTranslation();
  // ``null`` draft means "unchanged"; the agent cap is edited in the same draft.
  const [draft, setDraft] = useState<{ budgets: TCopilotBudgets; agent: number | null } | null>(null);
  const [isSaving, setIsSaving] = useState(false);

  const value = draft?.budgets ?? budgets;
  const agentValue = draft?.agent ?? agentBudget;
  const set = (key: keyof TCopilotBudgets, next: number) =>
    setDraft((previous) => ({
      budgets: { ...(previous?.budgets ?? budgets), [key]: next > 0 ? next : null },
      agent: previous?.agent ?? agentBudget,
    }));
  const setAgent = (next: number) =>
    setDraft((previous) => ({ budgets: previous?.budgets ?? budgets, agent: next > 0 ? next : null }));

  const save = async () => {
    if (draft === null) return;
    setIsSaving(true);
    try {
      const response = await copilotService.updateWorkspaceAgentSettings(workspaceSlug, {
        budgets: {
          workspace_token_budget: draft.budgets.workspace_token_budget,
          user_token_budget: draft.budgets.user_token_budget,
        },
        agent_daily_tokens: draft.agent,
      });
      onSaved(response?.budgets ?? draft.budgets, response?.agent_daily_tokens ?? draft.agent);
      setDraft(null);
      setToast({ type: "success", title: "Saved", message: "Usage budgets updated." });
    } catch {
      setToast({ type: "error", title: "Error", message: "Could not save the usage budgets." });
    } finally {
      setIsSaving(false);
    }
  };

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-col gap-1">
        <h3 className="text-h6-medium text-primary">Daily usage</h3>
        <p className="text-body-sm-regular text-tertiary">
          How many tokens the copilot may spend each day. Leave a box at 0 for no limit. A spent limit stops answers
          until the next day instead of failing with an error from the AI provider.
        </p>
      </div>
      <div className="flex flex-wrap items-start gap-6">
        <NumberField
          label="Whole workspace, per day"
          hint="All members together. 0 means no limit."
          value={budgetAsNumber(value.workspace_token_budget)}
          min={0}
          max={100000000}
          onChange={(next) => set("workspace_token_budget", next)}
          testId="budget-workspace"
        />
        <NumberField
          label="Each person, per day"
          hint="One member at a time. 0 means no limit."
          value={budgetAsNumber(value.user_token_budget)}
          min={0}
          max={100000000}
          onChange={(next) => set("user_token_budget", next)}
          testId="budget-user"
        />
        <NumberField
          label={t("copilot.agents.budget_label")}
          hint={t("copilot.agents.budget_hint")}
          value={budgetAsNumber(agentValue)}
          min={0}
          max={100000000}
          onChange={setAgent}
          testId="budget-agents"
        />
      </div>
      {isAdmin && draft !== null && (
        <div className="flex items-center gap-2">
          <Button
            size="sm"
            stretch="auto"
            variant="primary"
            onClick={save}
            disabled={isSaving}
            loading={isSaving}
            label="Save usage limits"
          />
          <Button
            size="sm"
            stretch="auto"
            variant="secondary"
            onClick={() => setDraft(null)}
            disabled={isSaving}
            label="Cancel"
          />
        </div>
      )}
    </div>
  );
});

/**
 * The workspace admin's switch for model-written step titles.
 *
 * Off by default: with it off, every step keeps the line the server assembled
 * from the call's own arguments — free, instant, and identical for everyone.
 * With it on, each read step also asks the person's own AI provider for a short
 * title, cached so the same step is never paid for twice. A title that cannot
 * be made is simply not shown, so the steps always read.
 */
export const WorkspaceStepTitlesSection = observer(function WorkspaceStepTitlesSection({
  workspaceSlug,
  isAdmin,
  enabled,
  onSaved,
}: Props & { enabled: boolean; onSaved: (next: boolean) => void }) {
  const [draft, setDraft] = useState<boolean | null>(null);
  const [isSaving, setIsSaving] = useState(false);

  const value = draft ?? enabled;

  const save = async () => {
    if (draft === null) return;
    setIsSaving(true);
    try {
      const response = await copilotService.updateWorkspaceAgentSettings(workspaceSlug, { llm_step_titles: draft });
      onSaved(response?.llm_step_titles ?? draft);
      setDraft(null);
      setToast({ type: "success", title: "Saved", message: "Step titles updated." });
    } catch {
      setToast({ type: "error", title: "Error", message: "Could not save the step title setting." });
    } finally {
      setIsSaving(false);
    }
  };

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-col gap-1">
        <h3 className="text-h6-medium text-primary">Step titles</h3>
        <p className="text-body-sm-regular text-tertiary">
          When the copilot works, it shows a line for each step. Turn this on to have the model write each line from
          what the step is doing, using each person's own AI provider. It is off by default: the built-in lines are free
          and always correct, and a title that cannot be made quietly falls back to them.
        </p>
      </div>
      <label className="flex cursor-pointer items-start justify-between gap-4 rounded-md border border-subtle px-4 py-3">
        <span className="flex flex-col">
          <span className="text-body-sm-medium text-primary">Let the model title each step</span>
          <span className="text-caption-sm-regular text-tertiary">
            Costs a small model call per new step, cached afterwards. Budgets still apply.
          </span>
        </span>
        <input
          type="checkbox"
          className="mt-1 size-4"
          checked={value}
          disabled={!isAdmin || isSaving}
          aria-label="Let the model title each step"
          data-testid="llm-step-titles"
          onChange={(event) => setDraft(event.target.checked)}
        />
      </label>
      {isAdmin && draft !== null && (
        <div className="flex items-center gap-2">
          <Button
            size="sm"
            stretch="auto"
            variant="primary"
            onClick={save}
            disabled={isSaving}
            loading={isSaving}
            label="Save step titles"
          />
          <Button
            size="sm"
            stretch="auto"
            variant="secondary"
            onClick={() => setDraft(null)}
            disabled={isSaving}
            label="Cancel"
          />
        </div>
      )}
    </div>
  );
});

/** Read the workspace settings payload once for all three new sections. */
export function useWorkspaceCopilotSettings(workspaceSlug: string) {
  return useSWR(`WORKSPACE_COPILOT_AGENT_SETTINGS_${workspaceSlug}`, () =>
    copilotService.getWorkspaceAgentSettings(workspaceSlug)
  );
}

/** Seconds as a friendly duration: "10 minutes", "1 hour", "45 seconds". */
function describeWindow(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) return "0 seconds";
  if (seconds % 3600 === 0) return `${seconds / 3600} hour${seconds === 3600 ? "" : "s"}`;
  if (seconds % 60 === 0) return `${seconds / 60} minute${seconds === 60 ? "" : "s"}`;
  return `${seconds} second${seconds === 1 ? "" : "s"}`;
}

/**
 * How much description history the workspace keeps.
 *
 * The cap is the admin's to change; the dedup window is owned by the instance
 * (an environment setting), so it is shown read-only for context — changing it
 * needs a redeploy. Identical consecutive saves never spend a slot, and the
 * helper text says so, because that is the part people notice ("I edited and
 * there is no new version").
 */
export const WorkspaceVersionHistorySection = observer(function WorkspaceVersionHistorySection({
  workspaceSlug,
  isAdmin,
  versionHistory,
  onSaved,
}: Props & {
  versionHistory: TVersionHistorySettings;
  onSaved: (next: TVersionHistorySettings) => void;
}) {
  const [draft, setDraft] = useState<number | null>(null);
  const [isSaving, setIsSaving] = useState(false);
  const { min, max } = versionHistory.range;

  const value = draft ?? versionHistory.limit;
  const isDirty = draft !== null && draft !== versionHistory.limit;

  const save = async () => {
    if (draft === null) return;
    setIsSaving(true);
    try {
      const response = await copilotService.updateWorkspaceAgentSettings(workspaceSlug, {
        version_history: { limit: draft },
      });
      if (response?.version_history) onSaved(response.version_history);
      setDraft(null);
      setToast({ type: "success", title: "Saved", message: "Version history updated." });
    } catch {
      setToast({ type: "error", title: "Error", message: "Could not save the version history setting." });
    } finally {
      setIsSaving(false);
    }
  };

  const reset = async () => {
    setIsSaving(true);
    try {
      // null clears the workspace value, so the workspace follows the instance
      // default — including if an operator later changes it via the env.
      const response = await copilotService.updateWorkspaceAgentSettings(workspaceSlug, {
        version_history: { limit: null },
      });
      if (response?.version_history) onSaved(response.version_history);
      setDraft(null);
      setToast({ type: "success", title: "Reset", message: "Back to the instance default." });
    } catch {
      setToast({ type: "error", title: "Error", message: "Could not reset the version history setting." });
    } finally {
      setIsSaving(false);
    }
  };

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-col gap-1">
        <h3 className="text-h6-medium text-primary">Version history</h3>
        <p className="text-body-sm-regular text-tertiary">
          How many earlier versions of a work item description or a page are kept, per item. The oldest are dropped
          first. A save that changes nothing — identical to the version before it — is not recorded at all, so it never
          takes one of these slots.
        </p>
      </div>
      <div className="flex flex-wrap items-start gap-6">
        <NumberField
          label="Versions kept per item"
          hint={`${versionHistory.instance_limit} by default. Between ${min} and ${max}.`}
          value={value}
          min={min}
          max={max}
          onChange={(next) => setDraft(next)}
          testId="version-history-limit"
        />
        <div className="flex flex-col gap-1">
          <span className="text-body-sm-medium text-primary">Saves merged into one version</span>
          <span className="text-caption-sm-regular text-tertiary">
            Saves by the same person within {describeWindow(versionHistory.dedup_window_seconds)} become one version.
            Set for the whole instance (VERSION_DEDUP_WINDOW_SECONDS).
          </span>
          <span className="text-body-sm-regular text-secondary" data-testid="version-history-window">
            {describeWindow(versionHistory.dedup_window_seconds)}
          </span>
        </div>
      </div>
      {isAdmin && isDirty && (
        <div className="flex items-center gap-2">
          <Button
            size="sm"
            stretch="auto"
            variant="primary"
            onClick={save}
            disabled={isSaving}
            loading={isSaving}
            label="Save version history"
            data-testid="version-history-save"
          />
          <Button
            size="sm"
            stretch="auto"
            variant="secondary"
            onClick={() => setDraft(null)}
            disabled={isSaving}
            label="Cancel"
          />
        </div>
      )}
      {isAdmin && (
        <button
          type="button"
          className="w-fit text-caption-sm-regular text-accent-primary hover:underline disabled:opacity-50"
          disabled={isSaving || value === versionHistory.instance_limit}
          onClick={reset}
        >
          Reset to the instance default ({versionHistory.instance_limit})
        </button>
      )}
    </div>
  );
});
