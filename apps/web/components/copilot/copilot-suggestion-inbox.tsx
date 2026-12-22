/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import { observer } from "mobx-react";
import { InboxOutline, RefreshOutline } from "@makeplane/propel/icons";
import { Button } from "@makeplane/propel/components/button";
import { useTranslation } from "@plane/i18n";
import { AICopilotService } from "@plane/services";
import { setToast } from "@plane/blocks/toast";
import type { TAICopilotSuggestion, TAICopilotSuggestionInbox } from "@plane/types";
import { cn } from "@plane/utils";
// hooks
import { useCopilot } from "@/hooks/store/use-copilot";
// local
import { SuggestionCard } from "./suggestion-card";
import type { TSuggestionRuling } from "./suggestion-rulings";

const copilotService = new AICopilotService();

type Props = {
  workspaceSlug: string;
  /** The last inbox page loaded (fetching is owned by the panel, shared with the home widget). */
  data?: TAICopilotSuggestionInbox;
  isLoading: boolean;
  error?: string | null;
  /** Reload the list after a decision (and the launcher badge). */
  refresh: () => void;
  /** Close the inbox and go back to the chat. */
  onBackToChat: () => void;
  /** The decide endpoint settled a ruling; the panel turns the row into a card. */
  onResume: (suggestion: TAICopilotSuggestion) => void;
};

/**
 * The agent suggestion inbox, as the Copilot panel's "Suggestions" tab.
 *
 * Every row is a suggestion an agent's background run proposed: a proposal card
 * with its before/after diff, the agent that made it and why it fired. Deciding
 * is one click. Approve and Reject are collected as rulings and applied together
 * so the shared resume path (card 14) runs each approved write exactly once and
 * can narrate the outcome; Snooze and "Pause this agent" act immediately. Only a
 * user the workspace's approval policy allows sees Approve; everyone else sees
 * "waiting for an admin" and can still snooze their own view.
 */
export const CopilotSuggestionInbox = observer(function CopilotSuggestionInbox(props: Props) {
  const { workspaceSlug, data, isLoading, error, refresh, onBackToChat, onResume } = props;
  const { t } = useTranslation();
  const { setSuggestionCount } = useCopilot();
  const [tab, setTab] = useState<"open" | "done">("open");
  // Rulings made in this visit, applied on "Apply" through the resume path.
  const [rulings, setRulings] = useState<Record<string, TSuggestionRuling>>({});
  const [applying, setApplying] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);

  // Stable identity: an absent page is one frozen empty list, not a new array
  // on every render, so the memo and the apply callback stay put.
  const suggestions = useMemo(() => data?.suggestions ?? [], [data?.suggestions]);
  const permissions = data?.permissions;
  const canApprove = Boolean(permissions?.can_approve);
  const visible = useMemo(
    () => suggestions.filter((row) => (tab === "open" ? row.status === "pending" : row.status !== "pending")),
    [suggestions, tab]
  );
  const pendingRulings = Object.entries(rulings);
  const approveCount = pendingRulings.filter(([, ruling]) => ruling.action === "approve").length;

  // Keep the launcher badge in step with what the server just returned, on the
  // first render and whenever a reload brings a new count.
  const serverCount = data?.count?.total;
  useEffect(() => {
    if (typeof serverCount === "number") setSuggestionCount(serverCount);
  }, [serverCount, setSuggestionCount]);

  const rule = (suggestion: TAICopilotSuggestion, ruling: TSuggestionRuling) => {
    setRulings((current) => {
      const next = { ...current };
      if (ruling.action === "clear") delete next[suggestion.id];
      else next[suggestion.id] = ruling;
      return next;
    });
  };

  const snooze = async (suggestion: TAICopilotSuggestion) => {
    setBusyId(suggestion.id);
    try {
      await copilotService.decideCopilotSuggestion(workspaceSlug, suggestion.id, { action: "snooze", minutes: 60 });
      setToast({ type: "success", title: t("copilot.inbox.snoozed") });
      refresh();
    } catch {
      setToast({ type: "error", title: t("copilot.inbox.error_decide") });
    } finally {
      setBusyId(null);
    }
  };

  const unsnooze = async (suggestion: TAICopilotSuggestion) => {
    setBusyId(suggestion.id);
    try {
      await copilotService.decideCopilotSuggestion(workspaceSlug, suggestion.id, { action: "unsnooze" });
      refresh();
    } catch {
      setToast({ type: "error", title: t("copilot.inbox.error_decide") });
    } finally {
      setBusyId(null);
    }
  };

  const pauseRule = async (suggestion: TAICopilotSuggestion) => {
    setBusyId(suggestion.id);
    try {
      await copilotService.decideCopilotSuggestion(workspaceSlug, suggestion.id, { action: "pause_rule" });
      setToast({ type: "success", title: t("copilot.inbox.paused_rule", { name: suggestion.rule?.name ?? "" }) });
      refresh();
    } catch {
      setToast({ type: "error", title: t("copilot.inbox.error_decide") });
    } finally {
      setBusyId(null);
    }
  };

  /** Reject a ruling with no model call: the decision alone settles the row. */
  /**
   * Reject one row immediately: the decision alone settles it and the write
   * never runs, so it needs no model call and no batch. Unlike approving, a
   * rejection changes nothing a person has to watch, so waiting for "Apply"
   * would only add a step.
   */
  const rejectNow = async (suggestion: TAICopilotSuggestion, note?: string) => {
    setBusyId(suggestion.id);
    try {
      await copilotService.decideCopilotSuggestion(workspaceSlug, suggestion.id, { action: "reject", note });
      setToast({ type: "success", title: t("copilot.inbox.rejected") });
      refresh();
    } catch {
      setToast({ type: "error", title: t("copilot.inbox.error_decide") });
    } finally {
      setBusyId(null);
    }
  };

  /**
   * Apply the collected rulings. Approvals go through the resume endpoint —
   * the same request a chat card makes — so each write runs once, under this
   * user's permissions, and lands in the change history with Undo. A rejected
   * row is recorded by the same request (``rejected`` outcome).
   */
  const applyRulings = useCallback(async () => {
    if (!pendingRulings.length) return;
    setApplying(true);
    try {
      const byId = new Map(suggestions.map((row) => [row.id, row]));
      const outcomes = pendingRulings.map(([id, ruling]) =>
        ruling.action === "approve"
          ? { id, approved: true as const }
          : { id, rejected: true as const, note: ruling.action === "reject" ? ruling.note : undefined }
      );
      await copilotService.resumeCopilotTurn(
        workspaceSlug,
        {
          messages: [{ role: "user", content: t("copilot.inbox.subtitle") }],
          turn: {
            id: `suggestions:${Date.now()}`,
            content: "",
            actions: pendingRulings.map(([id]) => ({ id, tool: byId.get(id)?.tool, arguments: {} })),
            tool_results: [],
          },
          decision: { outcomes },
        },
        { onEvent: () => undefined }
      );
      setToast({
        type: "success",
        title: approveCount > 0 ? t("copilot.inbox.undone_hint") : t("copilot.inbox.rejected"),
      });
      setRulings({});
      refresh();
      // Hand the first approved row to the panel so it can be shown in the chat
      // transcript next to the agent's explanation.
      const first = pendingRulings.find(([, ruling]) => ruling.action === "approve");
      if (first) {
        const suggestion = byId.get(first[0]);
        if (suggestion) onResume(suggestion);
      }
    } catch {
      setToast({ type: "error", title: t("copilot.inbox.error_decide") });
    } finally {
      setApplying(false);
    }
  }, [pendingRulings, suggestions, workspaceSlug, t, approveCount, refresh, onResume]);

  // Clear the ruling on a row when the server list reloads its status.
  const rulingFor = (id: string) => rulings[id];

  return (
    <div className="flex min-h-0 flex-1 flex-col" data-testid="copilot-suggestion-inbox">
      <div className="flex items-center justify-between gap-2 border-b border-subtle px-2 py-1.5">
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={onBackToChat}
            className="text-caption-sm-regular text-tertiary hover:text-primary"
            data-testid="suggestions-back-to-chat"
          >
            {t("copilot.panel.back_to_chat")}
          </button>
        </div>
        <button
          type="button"
          onClick={() => {
            refresh();
          }}
          className="grid size-6 place-items-center rounded-sm text-tertiary hover:bg-layer-1"
          aria-label={t("copilot.inbox.loading")}
          title={t("copilot.inbox.loading")}
          data-testid="suggestions-refresh"
        >
          <RefreshOutline className={cn("size-4", isLoading && "animate-spin")} />
        </button>
      </div>

      <div className="flex items-center gap-1 border-b border-subtle px-2" role="tablist">
        {(["open", "done"] as const).map((key) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={tab === key}
            onClick={() => setTab(key)}
            className={cn(
              "-mb-px border-b-2 px-2 py-1.5 text-caption-md-medium",
              tab === key ? "border-accent-primary text-primary" : "border-transparent text-tertiary hover:text-primary"
            )}
            data-testid={`suggestions-tab-${key}`}
          >
            {key === "open" ? t("copilot.inbox.open_tab") : t("copilot.inbox.done_tab")}
          </button>
        ))}
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto px-2 py-2">
        {isLoading && !data ? (
          <p className="px-1 py-6 text-center text-caption-sm-regular text-tertiary">{t("copilot.inbox.loading")}</p>
        ) : error ? (
          <p
            className="px-1 py-6 text-center text-caption-sm-regular text-danger-primary"
            data-testid="suggestions-error"
          >
            {error}
          </p>
        ) : visible.length === 0 ? (
          <div className="flex flex-col items-center gap-2 px-4 py-10 text-center" data-testid="suggestions-empty">
            <InboxOutline className="size-6 text-tertiary" />
            <p className="text-caption-sm-regular text-tertiary">
              {tab === "open" ? t("copilot.inbox.empty") : t("copilot.inbox.empty_done")}
            </p>
          </div>
        ) : (
          <div className="flex flex-col gap-2">
            {visible.map((suggestion) => (
              <SuggestionCard
                key={suggestion.id}
                suggestion={suggestion}
                canApprove={canApprove}
                ruling={rulingFor(suggestion.id)}
                busy={busyId === suggestion.id}
                onRule={(ruling) => rule(suggestion, ruling)}
                onSnooze={() => void snooze(suggestion)}
                onUnsnooze={() => void unsnooze(suggestion)}
                onPauseRule={() => void pauseRule(suggestion)}
                onConfirmReject={(note) => void rejectNow(suggestion, note)}
              />
            ))}
          </div>
        )}
      </div>

      {pendingRulings.length > 0 && (
        <div className="flex items-center justify-between gap-2 border-t border-subtle px-2 py-2">
          <span className="text-caption-sm-regular text-tertiary">
            {t("copilot.inbox.affected_one", { count: pendingRulings.length })}
          </span>
          <div className="flex items-center gap-2">
            <Button
              variant="secondary"
              size="sm"
              stretch="auto"
              label={t("copilot.inbox.clear")}
              onClick={() => setRulings({})}
            />
            <Button
              variant="primary"
              size="sm"
              stretch="auto"
              label={t("copilot.inbox.apply", { count: pendingRulings.length })}
              onClick={() => void applyRulings()}
              loading={applying}
              data-testid="suggestions-apply"
            />
          </div>
        </div>
      )}
    </div>
  );
});
