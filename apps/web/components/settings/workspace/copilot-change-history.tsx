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
import { useTranslation } from "@plane/i18n";
import { AICopilotService } from "@plane/services";
import type { TAICopilotChange } from "@plane/types";
import { cn } from "@plane/utils";

const copilotService = new AICopilotService();

type Props = {
  workspaceSlug: string;
};

/** A single change row: who, what, when, and an undo/redo affordance. */
function ChangeRow({
  change,
  workspaceSlug,
  onChanged,
}: {
  change: TAICopilotChange;
  workspaceSlug: string;
  onChanged: () => void;
}) {
  const { t } = useTranslation();
  const [busy, setBusy] = useState(false);

  const undo = async () => {
    setBusy(true);
    try {
      await copilotService.undoProposal(workspaceSlug, change.id);
      onChanged();
    } catch {
      // The undo endpoint surfaces its own conflict / not-undoable error; the
      // list re-fetches so the row reflects whatever the server decided.
      onChanged();
    } finally {
      setBusy(false);
    }
  };

  const isUndone = change.undone_at !== null;

  return (
    <div className="flex items-start justify-between gap-4 px-4 py-3" data-testid="change-history-row">
      <div className="flex min-w-0 flex-col gap-1">
        <div className="flex items-center gap-2">
          <span className="truncate text-body-sm-regular text-secondary">
            {change.user.display_name || change.user.email}
          </span>
          <span
            className={cn(
              "shrink-0 rounded px-1.5 py-0.5 text-caption-xs-regular",
              isUndone ? "bg-subtle text-tertiary" : "bg-accent-subtle text-accent-primary"
            )}
          >
            {isUndone ? t("copilot.history.undone") : t("copilot.history.not_undone")}
          </span>
        </div>
        <p className="text-body-sm-regular text-primary">{change.description}</p>
        <p className="text-caption-sm-regular text-tertiary">
          {t("copilot.history.what")} · {change.tool}
          {change.affected_count > 0
            ? ` · ${t("copilot.history.affected_items", { count: change.affected_count })}`
            : ""}
        </p>
      </div>
      {!isUndone && (
        <Button
          variant="secondary"
          size="sm"
          stretch="auto"
          label={t("copilot.history.undo")}
          onClick={undo}
          loading={busy}
        />
      )}
    </div>
  );
}

/**
 * The workspace change-history list: every applied copilot (or rule) change,
 * newest first, each undoable in place.
 *
 * Renders inside the workspace AI settings screen, beneath the feedback list,
 * so admins (and members viewing their own changes) reach it from Settings →
 * AI → History.
 */
export const CopilotChangeHistory = observer(function CopilotChangeHistory(props: Props) {
  const { workspaceSlug } = props;
  const { t } = useTranslation();
  const [source, setSource] = useState<string>("");
  const [undone, setUndone] = useState<string>("");

  const key = `WORKSPACE_COPILOT_CHANGES_${workspaceSlug}_${source}_${undone}`;
  const { data, isLoading, mutate } = useSWR(key, () =>
    copilotService.getCopilotChangeHistory(workspaceSlug, {
      page: 1,
      page_size: 50,
      source: source ? (source as "chat" | "rule") : undefined,
      undone: undone === "" ? undefined : undone === "true",
    })
  );

  const changes = useMemo(() => data?.changes ?? [], [data]);

  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-col gap-1">
        <h3 className="text-h6-medium text-primary">{t("copilot.history.title")}</h3>
        <p className="text-body-sm-regular text-tertiary">{t("copilot.history.subtitle")}</p>
      </div>

      <div className="flex items-center gap-3">
        <select
          className="bg-surface rounded-sm border border-subtle px-2 py-1 text-caption-sm-regular text-secondary"
          value={source}
          onChange={(event) => setSource(event.target.value)}
          data-testid="change-history-source-filter"
        >
          <option value="">
            {t("copilot.history.filters.source")}: {t("copilot.history.filters.all")}
          </option>
          <option value="chat">{t("copilot.history.chat")}</option>
          <option value="rule">{t("copilot.history.rule")}</option>
        </select>
        <select
          className="bg-surface rounded-sm border border-subtle px-2 py-1 text-caption-sm-regular text-secondary"
          value={undone}
          onChange={(event) => setUndone(event.target.value)}
          data-testid="change-history-status-filter"
        >
          <option value="">
            {t("copilot.history.filters.undone")}: {t("copilot.history.filters.all")}
          </option>
          <option value="false">{t("copilot.history.not_undone")}</option>
          <option value="true">{t("copilot.history.undone")}</option>
        </select>
      </div>

      {isLoading ? (
        <p className="py-4 text-caption-sm-regular text-tertiary">{t("copilot.history.loading")}</p>
      ) : changes.length === 0 ? (
        <p className="py-4 text-caption-sm-regular text-tertiary">{t("copilot.history.empty")}</p>
      ) : (
        <div className="flex flex-col divide-y divide-subtle rounded-md border border-subtle">
          {changes.map((change) => (
            <ChangeRow key={change.id} change={change} workspaceSlug={workspaceSlug} onChanged={() => void mutate()} />
          ))}
        </div>
      )}
    </div>
  );
});
