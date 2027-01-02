/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useState } from "react";
import useSWR from "swr";
// plane imports
import { setToast } from "@plane/blocks/toast";
import { useTranslation } from "@plane/i18n";
import { AICopilotService } from "@plane/services";
import type { TCopilotBuiltinAgent } from "@plane/types";
import { cn } from "@plane/utils";
// hooks
import { useProject } from "@/hooks/store/use-project";

const copilotService = new AICopilotService();

type TDigestFrequency = "weekly" | "daily";

/** How many quiet days make work stale unless the person says otherwise. */
const DEFAULT_STALE_DAYS = 7;
const MIN_STALE_DAYS = 1;
const MAX_STALE_DAYS = 365;

/**
 * Personal → Copilot → "My agents" → "Ready to use".
 *
 * The agents Plane ships, listed so a person can switch one on for themselves
 * in one click instead of writing one. It only ever adds a *personal* rule, so
 * it cannot change what the workspace offers; a row the workspace blocks says
 * so and stays disabled rather than looking like it would work.
 */
export function CopilotReadyAgents({ workspaceSlug }: { workspaceSlug: string }) {
  const { t } = useTranslation();
  const { data, mutate, isLoading } = useSWR(workspaceSlug ? `COPILOT_BUILTIN_AGENTS_${workspaceSlug}` : null, () =>
    copilotService.getCopilotBuiltinAgents(workspaceSlug)
  );
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [digestFrequency, setDigestFrequency] = useState<TDigestFrequency>("weekly");
  // Stale work asks how many quiet days count; the shipped default is 7.
  const [staleDays, setStaleDays] = useState(String(DEFAULT_STALE_DAYS));
  const [addedKey, setAddedKey] = useState<string | null>(null);
  // The cycle report reports on one project's cycles, so it is added for one.
  const [cycleProject, setCycleProject] = useState("");
  const { fetchProjects } = useProject();
  const { data: projects } = useSWR(
    workspaceSlug ? `WORKSPACE_PROJECTS_${workspaceSlug}` : null,
    workspaceSlug ? () => fetchProjects(workspaceSlug) : null,
    { revalidateIfStale: false, revalidateOnFocus: false }
  );
  const cycleProjects = (projects ?? []).filter((project) => !project.archived_at);

  // A message about one row is about that row only: drop it once the list has
  // been re-read, so it never reads as "added" next to a different agent.
  useEffect(() => {
    setAddedKey(null);
  }, [data]);

  if (!workspaceSlug) return null;
  if (isLoading || !data) {
    return <div className="py-6 text-body-sm-regular text-tertiary">{t("copilot.agents.loading")}</div>;
  }
  if (!data.permissions.can_create_personal) return null;

  // ``workspace_enabled`` is absent on an older response; only an explicit
  // false hides an agent here, and the row below still explains a block.
  const offered = data.agents.filter((agent) => agent.workspace_enabled !== false);
  if (offered.length === 0) return null;

  /** Why a row's Add button is off, or "" when it can be pressed. */
  const blockedReason = (agent: TCopilotBuiltinAgent): string => {
    if (!agent.workspace_enabled) return t("copilot.agents.ready_blocked_admin");
    if (!agent.project_enabled) return t("copilot.agents.project_workspace_blocked");
    if (!data.workspace.agents_enabled) return t("copilot.agents.mine_workspace_off");
    return "";
  };

  const add = async (agent: TCopilotBuiltinAgent) => {
    setBusyKey(agent.key);
    try {
      // Only an agent that offers ``stale_days`` gets one; a day count the
      // field cannot vouch for is never sent, so Add cannot fail on a typo.
      const days = Number(staleDays.trim());
      const staleOption =
        agent.preferences?.includes("stale_days") &&
        Number.isInteger(days) &&
        days >= MIN_STALE_DAYS &&
        days <= MAX_STALE_DAYS
          ? { stale_days: days }
          : {};
      await copilotService.addCopilotBuiltinAgent(workspaceSlug, {
        builtin_key: agent.key,
        // Only the digest takes a frequency; the backend rejects it elsewhere.
        ...(agent.key === "weekly_digest" ? { digest_frequency: digestFrequency } : {}),
        // The cycle report is project-scoped; without a project it never fires.
        ...(agent.key === "cycle_report" ? { project_id: cycleProject } : {}),
        ...staleOption,
      });
      setAddedKey(agent.key);
      // Re-read so the row shows it is on, rather than trusting our own guess.
      await mutate();
    } catch (error) {
      setToast({
        type: "error",
        title: t("copilot.agents.error_title"),
        message: (error as { error?: string })?.error ?? t("copilot.agents.error_save"),
      });
    } finally {
      setBusyKey(null);
    }
  };

  return (
    <div className="flex flex-col gap-2" data-testid="ready-agents">
      <div className="flex flex-col gap-1">
        <h3 className="text-h6-medium text-primary">{t("copilot.agents.ready_title")}</h3>
        <p className="text-body-sm-regular text-tertiary">{t("copilot.agents.ready_explanation")}</p>
      </div>

      <div className="flex flex-col divide-y divide-subtle rounded-md border border-subtle">
        {offered.map((agent) => {
          const blocked = blockedReason(agent);
          const added = addedKey === agent.key;
          return (
            <div
              key={agent.key}
              className="flex flex-wrap items-start justify-between gap-3 px-4 py-3"
              data-testid={`ready-agent-${agent.key}`}
            >
              <div className="flex min-w-0 flex-col gap-0.5">
                <span className="text-body-sm-regular text-primary">{agent.label}</span>
                <span className="text-caption-sm-regular text-tertiary">{agent.description}</span>
                {blocked && <span className="text-caption-sm-regular text-tertiary">{blocked}</span>}
                {added && (
                  <span className="text-caption-sm-regular text-success-primary" data-testid="ready-agent-added">
                    {t("copilot.agents.ready_added")}
                  </span>
                )}
              </div>

              <div className="flex items-center gap-2">
                {agent.key === "weekly_digest" && (
                  <div
                    className="flex items-center gap-0.5 rounded-md border border-subtle p-0.5"
                    role="group"
                    aria-label={t("copilot.agents.ready_frequency_label")}
                  >
                    {(["weekly", "daily"] as const).map((frequency) => (
                      <button
                        key={frequency}
                        type="button"
                        className={cn(
                          "rounded px-2 py-0.5 text-caption-sm-regular",
                          digestFrequency === frequency
                            ? "bg-surface-2 text-primary"
                            : "text-tertiary hover:text-primary"
                        )}
                        aria-pressed={digestFrequency === frequency}
                        disabled={busyKey !== null}
                        onClick={() => setDigestFrequency(frequency)}
                        data-testid={`ready-agent-frequency-${frequency}`}
                      >
                        {frequency === "weekly" ? t("copilot.agents.ready_weekly") : t("copilot.agents.ready_daily")}
                      </button>
                    ))}
                  </div>
                )}

                {agent.key === "cycle_report" && (
                  <select
                    aria-label={t("common.project")}
                    className="rounded-sm border border-subtle bg-layer-1 px-2 py-1 text-body-sm-regular text-primary"
                    value={cycleProject}
                    disabled={busyKey !== null}
                    onChange={(event) => setCycleProject(event.target.value)}
                    data-testid="ready-agent-cycle-project"
                  >
                    <option value="">{t("common.project")}</option>
                    {cycleProjects.map((project) => (
                      <option key={project.id} value={project.id}>
                        {project.name}
                      </option>
                    ))}
                  </select>
                )}

                {agent.preferences?.includes("stale_days") && (
                  <label className="flex items-center gap-1 text-caption-sm-regular text-secondary">
                    <span>{t("copilot.agents.ready_stale_after")}</span>
                    <input
                      type="number"
                      min={MIN_STALE_DAYS}
                      max={MAX_STALE_DAYS}
                      step={1}
                      className="w-16 rounded-sm border border-subtle bg-layer-1 px-2 py-1 text-body-sm-regular text-primary"
                      value={staleDays}
                      placeholder={String(DEFAULT_STALE_DAYS)}
                      disabled={busyKey !== null || Boolean(blocked)}
                      onChange={(event) => setStaleDays(event.target.value)}
                      aria-label={t("copilot.agents.ready_stale_after")}
                      data-testid="ready-agent-stale-days"
                    />
                    <span>{t("copilot.agents.ready_stale_days_suffix")}</span>
                  </label>
                )}

                <button
                  type="button"
                  className="rounded-md border border-subtle px-2 py-1 text-body-sm-regular text-primary disabled:opacity-60"
                  disabled={Boolean(blocked) || busyKey !== null || (agent.key === "cycle_report" && !cycleProject)}
                  title={blocked || undefined}
                  onClick={() => void add(agent)}
                  data-testid={`ready-agent-add-${agent.key}`}
                >
                  {t("copilot.agents.ready_add")}
                </button>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
