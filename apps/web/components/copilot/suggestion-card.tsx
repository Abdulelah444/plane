/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import { observer } from "mobx-react";
import { ClockOutline, CloseOutline, PauseOutline } from "@makeplane/propel/icons";
import { Button } from "@makeplane/propel/components/button";
import { useTranslation } from "@plane/i18n";
import type { TAICopilotSuggestion, TCopilotDiffField, TCopilotPreviewDiff } from "@plane/types";
import { calculateTimeAgo, cn } from "@plane/utils";
// local
import type { TSuggestionRuling } from "./suggestion-rulings";

type Props = {
  suggestion: TAICopilotSuggestion;
  /** The workspace approval policy allows this caller to approve/reject. */
  canApprove: boolean;
  /** The collected ruling for this row, if any. */
  ruling?: TSuggestionRuling;
  busy: boolean;
  onRule: (ruling: TSuggestionRuling) => void;
  onSnooze: () => void;
  onUnsnooze: () => void;
  onPauseRule: () => void;
  /** Reject, once confirmed: recorded and applied immediately (nothing runs). */
  onConfirmReject: (note?: string) => void;
};

/** One field's before → after, side by side. */
function DiffField({ field }: { field: TCopilotDiffField }) {
  return (
    <div className="grid grid-cols-[6rem_1fr] gap-2 px-2 py-1 text-caption-sm-regular">
      <span className="truncate text-tertiary">{field.field}</span>
      <span className="flex flex-wrap items-center gap-1">
        <span className="decoration-danger-primary/60 text-secondary line-through">{field.before || "—"}</span>
        <span className="text-tertiary" aria-hidden>
          →
        </span>
        <span className="text-primary">{field.after || "—"}</span>
      </span>
    </div>
  );
}

/** The card-23 preview diff: the first item, then a count for the rest. */
function PreviewDiff({ diff }: { diff: TCopilotPreviewDiff }) {
  const first = diff.items[0];
  if (!first) return null;
  return (
    <div className="rounded-sm border border-subtle bg-layer-1" data-testid="suggestion-diff">
      {first.fields.map((field) => (
        <DiffField key={`${field.field}-${field.before}-${field.after}`} field={field} />
      ))}
      {diff.items.length > 1 && (
        <p className="px-2 py-1 text-caption-sm-regular text-tertiary">
          +{diff.items.length - 1} more {first.identifier ? `(${first.identifier}…)` : ""}
        </p>
      )}
    </div>
  );
}

/**
 * One agent suggestion: the write it wants to make, its diff, which agent made
 * it and why it fired, and the decision controls.
 *
 * Approve and Reject are rulings the inbox applies together through the shared
 * resume path, so a mis-click is undoable before anything runs. A caller the
 * approval policy does not allow sees "waiting for an admin" instead of Approve
 * — the API would refuse it anyway — but can still snooze their own view, and an
 * admin can pause the agent from here.
 */
export const SuggestionCard = observer(function SuggestionCard(props: Props) {
  const { suggestion, canApprove, ruling, busy, onRule, onSnooze, onUnsnooze, onPauseRule, onConfirmReject } = props;
  const { t } = useTranslation();
  const [note, setNote] = useState("");
  const [confirmingReject, setConfirmingReject] = useState(false);

  const isPending = suggestion.status === "pending";
  const isSnoozed = Boolean(suggestion.snoozed_until) && isPending;
  const decided = !isPending;
  const firing =
    suggestion.trigger?.type === "schedule"
      ? t("copilot.inbox.fired_by_schedule", { summary: suggestion.trigger?.summary ?? "" })
      : t("copilot.inbox.fired_by_event", { summary: suggestion.trigger?.summary ?? "" });

  const statusLabel =
    suggestion.status === "applied"
      ? t("copilot.inbox.status_applied")
      : suggestion.status === "rejected"
        ? t("copilot.inbox.status_rejected")
        : suggestion.status === "failed"
          ? t("copilot.inbox.status_failed")
          : suggestion.status === "expired"
            ? t("copilot.inbox.status_expired")
            : suggestion.status === "skipped"
              ? t("copilot.inbox.status_skipped")
              : "";

  return (
    <article
      className={cn(
        "flex flex-col gap-2 rounded-md border bg-layer-1 p-2",
        ruling?.action === "approve" && "border-success-strong",
        ruling?.action === "reject" && "border-danger-strong",
        !ruling && "border-subtle"
      )}
      data-testid="suggestion-card"
      data-status={suggestion.status}
    >
      <header className="flex items-start justify-between gap-2">
        <div className="flex min-w-0 flex-col gap-0.5">
          <span className="text-body-sm-medium text-primary" data-testid="suggestion-description">
            {suggestion.description}
          </span>
          <span className="text-caption-sm-regular text-tertiary" data-testid="suggestion-rule">
            {t("copilot.inbox.rule_label")}: {suggestion.rule?.name ?? ""}
          </span>
        </div>
        {decided && (
          <span className="shrink-0 rounded-sm bg-layer-2 px-1.5 py-0.5 text-caption-sm-regular text-tertiary">
            {statusLabel}
          </span>
        )}
      </header>

      <p className="text-caption-sm-regular text-secondary" data-testid="suggestion-trigger">
        {firing}
        {suggestion.trigger?.ran_at
          ? ` · ${t("copilot.inbox.ran_at", { time: calculateTimeAgo(suggestion.trigger.ran_at) })}`
          : ""}
      </p>

      {suggestion.preview_diff && <PreviewDiff diff={suggestion.preview_diff} />}

      {suggestion.affected_count > 1 && (
        <span className="text-caption-sm-regular text-tertiary">
          {t("copilot.inbox.affected_one", { count: suggestion.affected_count })}
        </span>
      )}

      {!decided && isSnoozed && (
        <p className="flex items-center gap-1 text-caption-sm-regular text-tertiary" data-testid="suggestion-snoozed">
          <ClockOutline className="size-3.5" />
          {t("copilot.inbox.snoozed_until", {
            time: suggestion.snoozed_until ? new Date(suggestion.snoozed_until).toLocaleTimeString() : "",
          })}
          <button type="button" className="ml-1 underline hover:text-primary" onClick={onUnsnooze} disabled={busy}>
            {t("copilot.inbox.unsnooze")}
          </button>
        </p>
      )}

      {decided ? (
        suggestion.status === "applied" ? (
          <p className="text-caption-sm-regular text-tertiary">{t("copilot.inbox.undone_hint")}</p>
        ) : null
      ) : canApprove ? (
        <div className="flex flex-col gap-2">
          {confirmingReject && !ruling ? (
            // Rejection is permanent for this suggestion, so it is never one
            // click: the second one records the ruling (with an optional note)
            // and the inbox applies it straight away — nothing is executed.
            <div className="flex flex-col gap-1">
              <input
                type="text"
                name="suggestion-note"
                value={note}
                onChange={(event) => setNote(event.target.value)}
                placeholder={t("copilot.inbox.rejection_note")}
                aria-label={t("copilot.inbox.rejection_note")}
                className="w-full rounded-sm border border-subtle bg-transparent px-2 py-1 text-caption-sm-regular"
                data-testid="suggestion-reject-note"
              />
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  className="rounded-sm bg-danger-primary px-2 py-1 text-caption-sm-medium text-white hover:opacity-90"
                  onClick={() => onConfirmReject(note.trim() || undefined)}
                  disabled={busy}
                  data-testid="suggestion-confirm-reject"
                >
                  {t("copilot.inbox.confirm_reject")}
                </button>
                <button
                  type="button"
                  className="rounded-sm px-2 py-1 text-caption-sm-medium text-tertiary hover:text-primary"
                  onClick={() => {
                    setConfirmingReject(false);
                    setNote("");
                  }}
                >
                  {t("copilot.inbox.cancel")}
                </button>
              </div>
            </div>
          ) : (
            <div className="flex flex-wrap items-center gap-1.5">
              <Button
                type="button"
                size="xs"
                stretch="auto"
                variant={ruling?.action === "approve" ? "secondary" : "primary"}
                label={t("copilot.inbox.approve")}
                onClick={() => onRule(ruling?.action === "approve" ? { action: "clear" } : { action: "approve" })}
                data-testid="suggestion-approve"
              />
              <Button
                type="button"
                size="xs"
                stretch="auto"
                variant="tertiary"
                label={t("copilot.inbox.reject")}
                onClick={() => setConfirmingReject(true)}
                data-testid="suggestion-reject"
              />
              <Button
                type="button"
                size="xs"
                stretch="auto"
                variant="tertiary"
                label={t("copilot.inbox.snooze")}
                icon={<ClockOutline className="size-3.5" />}
                onClick={onSnooze}
                loading={busy}
                data-testid="suggestion-snooze"
              />
              {suggestion.rule && (
                <button
                  type="button"
                  onClick={onPauseRule}
                  className="ml-auto flex items-center gap-1 text-caption-sm-regular text-tertiary hover:text-primary"
                  data-testid="suggestion-pause-rule"
                  disabled={busy}
                >
                  <PauseOutline className="size-3.5" />
                  {t("copilot.inbox.pause_rule")}
                </button>
              )}
            </div>
          )}
        </div>
      ) : (
        <div className="flex items-center justify-between gap-2">
          <p className="flex items-center gap-1 text-caption-sm-regular text-tertiary" data-testid="suggestion-waiting">
            <CloseOutline className="size-3.5" />
            {t("copilot.inbox.waiting_for_admin")}
          </p>
          <button
            type="button"
            onClick={onSnooze}
            className="text-caption-sm-regular text-tertiary hover:text-primary"
            data-testid="suggestion-snooze"
            disabled={busy}
          >
            {t("copilot.inbox.snooze")}
          </button>
        </div>
      )}
    </article>
  );
});
