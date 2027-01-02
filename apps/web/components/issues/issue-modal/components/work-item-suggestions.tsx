/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useMemo, useState } from "react";
import { observer } from "mobx-react";
import { AiStar1Outline, CloseOutline } from "@makeplane/propel/icons";
import { useTranslation } from "@plane/i18n";
import type { TIssue, TIssuePriorities } from "@plane/types";
// services
import { AICopilotService } from "@plane/services";
// hooks
import { useLabel } from "@/hooks/store/use-label";
import { useMember } from "@/hooks/store/use-member";
import { useModule } from "@/hooks/store/use-module";
import { useProjectState } from "@/hooks/store/use-project-state";
// local imports
import { useCopilotInlineEnabled, useCopilotSurface } from "@/components/copilot/use-copilot-inline";

/** The suggestions the server sends back, already filtered to the project's own choices. */
export type TWorkItemSuggestions = {
  label_ids: string[];
  assignee_id: string | null;
  priority: string | null;
  module_id: string | null;
  state_id: string | null;
};

const EMPTY: TWorkItemSuggestions = {
  label_ids: [],
  assignee_id: null,
  priority: null,
  module_id: null,
  state_id: null,
};

const copilotService = new AICopilotService();

/** One clickable chip: what it says, and what applying it does to the form. */
type TChip = {
  key: string;
  label: string;
  patch: Partial<TIssue>;
};

type Props = {
  projectId: string | null;
  workspaceSlug: string | undefined;
  title: string;
  description: string;
  /** The form's current values, so a chip the form already has is not offered. */
  values: Partial<TIssue>;
  /** Apply one suggestion to the form through the form's own `setValue`. */
  onApply: (patch: Partial<TIssue>) => void;
  /** The server call; injectable so tests drive it without a network. */
  suggest?: (
    workspaceSlug: string,
    projectId: string,
    payload: { title: string; description: string }
  ) => Promise<TWorkItemSuggestions>;
};

/**
 * "Suggest labels, assignee, priority and module" for the work-item create form.
 *
 * Nothing is guessed until the person presses the chip: one explicit, tool-free
 * model call returns suggestions the server already validated against the
 * project's own labels, members, modules and states, and each is applied by its
 * own click — so a wrong guess costs one click, not a broken form. A suggestion
 * the form already has is not offered. The whole strip disappears when the
 * inline entry points are switched off.
 */
export const WorkItemSuggestions = observer(function WorkItemSuggestions(props: Props) {
  const { projectId, workspaceSlug, title, description, values, onApply, suggest } = props;
  const { t } = useTranslation();
  // The form suggestions are both an entry point and a suggestion on the create form.
  const enabled = useCopilotInlineEnabled() && useCopilotSurface("createForm");
  const { getProjectLabelIds, getLabelById } = useLabel();
  const { getModuleById } = useModule();
  const { getStateById } = useProjectState();
  const { getUserDetails } = useMember();

  const [suggestions, setSuggestions] = useState<TWorkItemSuggestions>(EMPTY);
  const [dismissed, setDismissed] = useState<string[]>([]);
  const [applied, setApplied] = useState<string[]>([]);
  const [isLoading, setIsLoading] = useState(false);

  // A new project is a different set of choices: forget the old suggestions.
  useEffect(() => {
    setSuggestions(EMPTY);
    setDismissed([]);
    setApplied([]);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId]);

  const load = async () => {
    if (!enabled || !projectId || !workspaceSlug || isLoading) return;
    setIsLoading(true);
    try {
      const request =
        suggest ??
        ((slug: string, pid: string, payload: { title: string; description: string }) =>
          copilotService.getWorkItemSuggestions(slug, pid, payload));
      setSuggestions((await request(workspaceSlug, projectId, { title, description })) ?? EMPTY);
      setDismissed([]);
    } catch {
      // A failed suggestion is simply "no suggestions": never an error in the form.
      setSuggestions(EMPTY);
    } finally {
      setIsLoading(false);
    }
  };

  // Touched so a late project fetch (labels, modules) re-renders resolved names.
  const labelIdsTouched = projectId ? getProjectLabelIds(projectId) : undefined;
  const currentLabelIds = values.label_ids ?? [];
  const currentModuleIds = values.module_ids ?? [];

  const chips = useMemo<TChip[]>(() => {
    const list: TChip[] = [];
    for (const labelId of suggestions.label_ids ?? []) {
      if (currentLabelIds.includes(labelId)) continue;
      list.push({
        key: `label:${labelId}`,
        label: getLabelById(labelId)?.name ?? labelId,
        patch: { label_ids: [...currentLabelIds, labelId] },
      });
    }
    if (suggestions.assignee_id) {
      list.push({
        key: "assignee",
        label: getUserDetails(suggestions.assignee_id)?.display_name ?? t("copilot.ask.assignee"),
        patch: { assignee_ids: [suggestions.assignee_id] },
      });
    }
    if (suggestions.priority && suggestions.priority !== values.priority) {
      list.push({
        key: "priority",
        label: t(`issue.priority.${suggestions.priority}`),
        patch: { priority: suggestions.priority as TIssuePriorities },
      });
    }
    if (suggestions.module_id && !currentModuleIds.includes(suggestions.module_id)) {
      list.push({
        key: "module",
        label: getModuleById(suggestions.module_id)?.name ?? t("copilot.ask.module"),
        patch: { module_ids: [...currentModuleIds, suggestions.module_id] },
      });
    }
    if (suggestions.state_id && suggestions.state_id !== values.state_id) {
      list.push({
        key: "state",
        label: getStateById(suggestions.state_id)?.name ?? t("copilot.ask.state"),
        patch: { state_id: suggestions.state_id },
      });
    }
    return list;
    // Resolved names come from stores that change with the project, not per keystroke:
    // a late project fetch re-runs this through `labelIdsTouched` (the label list changed).
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, [suggestions, currentLabelIds, currentModuleIds, values.priority, values.state_id, labelIdsTouched]);

  if (!enabled) return null;

  const visible = chips.filter((chip) => !dismissed.includes(chip.key));
  const hasSuggestion = suggestions !== EMPTY && chips.length > 0;

  return (
    <div className="flex flex-wrap items-center gap-2" data-testid="work-item-suggestions">
      <button
        type="button"
        onClick={() => void load()}
        disabled={!title.trim() || isLoading}
        aria-busy={isLoading}
        className="inline-flex items-center gap-1.5 rounded-md border border-subtle px-2 py-1 text-body-xs-medium text-secondary transition-colors hover:bg-surface-2 hover:text-primary disabled:cursor-not-allowed disabled:opacity-50"
        data-testid="work-item-suggestions-button"
      >
        <AiStar1Outline className="size-3.5" />
        {isLoading ? t("copilot.thinking") : t("copilot.ask.suggest_attributes")}
      </button>
      {hasSuggestion && visible.length === 0 && !isLoading && (
        <span className="text-caption-sm-regular text-tertiary" data-testid="work-item-suggestions-applied">
          {t("copilot.ask.applied")}
        </span>
      )}
      {visible.map((chip) => (
        <span
          key={chip.key}
          className="inline-flex items-center gap-1 rounded-full border border-accent-subtle bg-accent-subtle pl-2 text-caption-sm-medium text-accent-primary"
          data-testid={`work-item-suggestion-${chip.key}`}
        >
          <button
            type="button"
            className="py-0.5"
            data-testid={`work-item-suggestion-apply-${chip.key}`}
            onClick={() => {
              onApply(chip.patch);
              setApplied((previous) => [...previous, chip.key]);
              // One suggestion per property: applied suggestions leave the row.
              setDismissed((previous) => [...previous, chip.key]);
            }}
          >
            {applied.includes(chip.key) ? `✓ ${chip.label}` : chip.label}
          </button>
          <button
            type="button"
            aria-label={t("common.remove")}
            onClick={() => setDismissed((previous) => [...previous, chip.key])}
            className="px-1 py-0.5 text-tertiary hover:text-primary"
            data-testid={`work-item-suggestion-dismiss-${chip.key}`}
          >
            <CloseOutline className="size-3" />
          </button>
        </span>
      ))}
    </div>
  );
});
