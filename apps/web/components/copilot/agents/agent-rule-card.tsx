/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import { observer } from "mobx-react";
// plane imports
import { Button } from "@makeplane/propel/components/button";
import { ClockOutline, PlayOutline, WarningTriangleOutline } from "@makeplane/propel/icons";
import { useTranslation } from "@plane/i18n";
import type { TCopilotAgentRule, TCopilotAgentRunNow } from "@plane/types";
import { cn } from "@plane/utils";

type Props = {
  rule: TCopilotAgentRule;
  /** This caller may pause, edit, delete and test this rule. */
  canEdit: boolean;
  onPause: (rule: TCopilotAgentRule, paused: boolean) => Promise<void> | void;
  /** Opens the rule's editor; when absent there is no editor to open, so no Edit button. */
  onEdit?: (rule: TCopilotAgentRule) => void;
  onDelete: (rule: TCopilotAgentRule) => Promise<void> | void;
  /** "Run now": the server answers with what it would suggest, saving nothing. */
  onRunNow: (rule: TCopilotAgentRule) => Promise<TCopilotAgentRunNow>;
};

/** One labelled row of the card: the plain label, then the value. */
function Row({ label, children, testId }: { label: string; children: React.ReactNode; testId?: string }) {
  return (
    <div className="grid grid-cols-[6.5rem_1fr] items-baseline gap-2 px-3 py-1.5">
      <span className="text-caption-sm-regular text-tertiary">{label}</span>
      <span className="min-w-0 text-body-sm-regular break-words text-secondary" data-testid={testId}>
        {children}
      </span>
    </div>
  );
}

/**
 * One proactive agent, laid out in the order a person asks about it: what runs
 * it, what it does, whose account pays, what it last did, and whether it is
 * healthy.
 *
 * The card never hides *why* an agent is not running: a paused rule shows the
 * server's plain sentence (connect a provider, an admin switched it off, a
 * budget is spent) right beside Pause/Resume. "Run now" previews what the agent
 * would suggest without saving anything, so switching an agent on is an
 * informed choice rather than a leap of faith.
 */
export const AgentRuleCard = observer(function AgentRuleCard(props: Props) {
  const { rule, canEdit, onPause, onEdit, onDelete, onRunNow } = props;
  const { t } = useTranslation();
  const [busy, setBusy] = useState<null | "pause" | "delete" | "run">(null);
  const [preview, setPreview] = useState<TCopilotAgentRunNow | null>(null);
  const [previewError, setPreviewError] = useState("");

  const paused = !rule.enabled || Boolean(rule.paused_code);
  const lastRun = rule.last_run;

  const run = async () => {
    setBusy("run");
    setPreviewError("");
    try {
      setPreview(await onRunNow(rule));
    } catch (error) {
      const message = (error as { error?: string })?.error;
      setPreviewError(message || t("copilot.agents.run_now_failed"));
    } finally {
      setBusy(null);
    }
  };

  return (
    <article
      className={cn("flex flex-col rounded-md border bg-layer-1", paused ? "border-warning-subtle" : "border-subtle")}
      data-testid="agent-rule-card"
      data-rule-id={rule.id}
      data-paused={paused ? "true" : "false"}
    >
      <header className="flex items-start justify-between gap-3 px-3 pt-3">
        <div className="flex min-w-0 flex-col gap-0.5">
          <h4 className="text-body-sm-medium text-primary" data-testid="agent-rule-name">
            {rule.name}
          </h4>
          <span className="text-caption-sm-regular text-tertiary" data-testid="agent-rule-status">
            {paused ? t("copilot.agents.status_paused") : t("copilot.agents.status_on")}
            {rule.builtin_key ? ` · ${t("copilot.agents.builtin_badge")}` : ""}
          </span>
        </div>
        {canEdit && (
          <div className="flex shrink-0 items-center gap-1">
            <Button
              variant="secondary"
              size="sm"
              stretch="auto"
              label={paused ? t("copilot.agents.resume") : t("copilot.agents.pause")}
              onClick={async () => {
                setBusy("pause");
                try {
                  await onPause(rule, !paused);
                } finally {
                  setBusy(null);
                }
              }}
              loading={busy === "pause"}
            />
            {onEdit && (
              <Button
                variant="secondary"
                size="sm"
                stretch="auto"
                label={t("copilot.agents.edit")}
                onClick={() => onEdit(rule)}
              />
            )}
            <Button
              variant="secondary"
              size="sm"
              stretch="auto"
              label={t("copilot.agents.delete")}
              onClick={async () => {
                setBusy("delete");
                try {
                  await onDelete(rule);
                } finally {
                  setBusy(null);
                }
              }}
              loading={busy === "delete"}
            />
          </div>
        )}
      </header>

      {paused && (
        <div
          className="mx-3 mt-2 flex items-start gap-2 rounded-sm border border-warning-subtle bg-warning-subtle/40 px-2 py-1.5"
          data-testid="agent-rule-paused-reason"
        >
          <WarningTriangleOutline className="mt-0.5 size-3.5 shrink-0 text-warning-primary" />
          <p className="text-caption-sm-regular text-secondary">
            {rule.paused_reason || t("copilot.agents.paused_generic")}
          </p>
        </div>
      )}

      <div className="mt-1 flex flex-col divide-y divide-subtle/60">
        <Row label={t("copilot.agents.row_when")} testId="agent-rule-trigger">
          <span className="flex items-center gap-1">
            <ClockOutline className="size-3 shrink-0 text-tertiary" />
            {rule.trigger_summary}
            {rule.project ? ` · ${rule.project.identifier}` : ` · ${t("copilot.agents.whole_workspace")}`}
          </span>
        </Row>
        <Row label={t("copilot.agents.row_does")} testId="agent-rule-instruction">
          {rule.instruction}
        </Row>
        {typeof rule.preferences?.stale_days === "number" && (
          // What the owner chose when they added the agent, not just the
          // sentence that happens to contain the same number.
          <Row label={t("copilot.agents.row_stale_after")} testId="agent-rule-stale-days">
            {t("copilot.agents.rule_stale_days_value", { days: rule.preferences.stale_days })}
          </Row>
        )}
        <Row label={t("copilot.agents.row_owner")} testId="agent-rule-owner">
          {rule.owner?.display_name || rule.owner?.email || "—"}
          {rule.kind === "workspace" ? ` · ${t("copilot.agents.shared_with_workspace")}` : ""}
        </Row>
        <Row label={t("copilot.agents.row_provider")} testId="agent-rule-provider">
          {rule.provider || t("copilot.agents.no_provider")}
        </Row>
        <Row label={t("copilot.agents.row_last_run")} testId="agent-rule-last-run">
          {lastRun
            ? `${new Date(lastRun.created_at).toLocaleString()} · ${lastRun.prompt_tokens + lastRun.completion_tokens} ${t(
                "copilot.agents.tokens"
              )} · ${lastRun.proposals_created} ${t("copilot.agents.suggestions")}`
            : t("copilot.agents.never_run")}
        </Row>
        <Row label={t("copilot.agents.row_today")} testId="agent-rule-tokens-today">
          {rule.tokens_today} {t("copilot.agents.tokens")}
        </Row>
      </div>

      <div className="flex items-center gap-2 px-3 py-2">
        <Button
          variant="secondary"
          size="sm"
          stretch="auto"
          label={t("copilot.agents.run_now")}
          icon={<PlayOutline className="size-3" />}
          onClick={run}
          loading={busy === "run"}
        />
        <span className="text-caption-sm-regular text-tertiary">{t("copilot.agents.run_now_hint")}</span>
      </div>

      {previewError && (
        <p className="px-3 pb-2 text-caption-sm-regular text-danger-primary" data-testid="agent-rule-run-error">
          {previewError}
        </p>
      )}

      {preview && (
        <div
          className="mx-3 mb-3 rounded-sm border border-subtle bg-layer-2 px-2 py-2"
          data-testid="agent-rule-preview"
        >
          <p className="text-body-sm-medium text-primary">{t("copilot.agents.preview_title")}</p>
          {preview.blocked_reason && (
            <p className="mt-1 text-caption-sm-regular text-warning-primary">{preview.blocked_reason}</p>
          )}
          {preview.report && <p className="mt-1 text-body-sm-regular text-secondary">{preview.report}</p>}
          {preview.suggestions.length > 0 ? (
            <ul className="mt-1 flex flex-col gap-1">
              {preview.suggestions.map((suggestion) => (
                <li key={suggestion.id} className="text-caption-sm-regular text-secondary">
                  • {suggestion.description}
                </li>
              ))}
            </ul>
          ) : (
            <p className="mt-1 text-caption-sm-regular text-tertiary">{t("copilot.agents.preview_empty")}</p>
          )}
          <p className="mt-1 text-caption-sm-regular text-tertiary">{t("copilot.agents.preview_nothing_saved")}</p>
        </div>
      )}
    </article>
  );
});
