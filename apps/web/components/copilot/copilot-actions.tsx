/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";
// plane imports
import { useTranslation } from "@plane/i18n";
import { Button } from "@makeplane/propel/components/button";
import { cn } from "@plane/utils";
import type { TAICopilotCardStatus, TCopilotDiffField, TCopilotPreviewDiff } from "@plane/types";
// hooks
import { useCopilot } from "@/hooks/store/use-copilot";
import { useMember } from "@/hooks/store/use-member";
import { useModule } from "@/hooks/store/use-module";
import { useProject } from "@/hooks/store/use-project";
import { useProjectState } from "@/hooks/store/use-project-state";
import { useRouterParams } from "@/hooks/store/use-router-params";
import type { TCopilotTurn } from "@/store/copilot.store";
import { CARD_EXPIRY_MS } from "@/store/copilot.store";
import { CopilotActionResultView } from "./copilot-result";
import { resolveProjectId } from "./copilot-result-utils";

type Action = TCopilotTurn["actions"][number];

const DESTRUCTIVE_ACTIONS = new Set([
  "delete_work_item",
  "archive_work_item",
  "delete_work_items",
  "archive_work_items",
  "vault_delete",
  "archive_module",
  "delete_module",
  "delete_view",
  "restore_page_version",
  // A description revert overwrites the current body; it is saved first, but
  // the card still warns before the overwrite.
  "restore_work_item_description",
  "archive_page",
  "delete_page",
  "delete_sticky",
  "delete_quick_link",
  "delete_draft",
  "archive_project",
  "remove_project_members",
  "create_webhook",
  "update_webhook",
  "delete_webhook",
  "delete_agent_rule",
]);
const PRIORITIES = ["none", "low", "medium", "high", "urgent"] as const;
const MODULE_STATUSES = ["backlog", "planned", "in-progress", "paused", "completed", "cancelled"] as const;

/** One proposed work item in a `create_work_items` batch, as edited on the card. */
type WorkItemDraft = {
  id: string;
  name: string;
  description_html: string;
  priority: string;
  state_id: string;
  module_id: string;
  include: boolean;
};

function itemDrafts(action: Action): WorkItemDraft[] {
  const raw = action.arguments.items;
  if (!Array.isArray(raw)) return [];
  return raw
    .map((item, index) => {
      const record = (item ?? {}) as Record<string, unknown>;
      return {
        id: `item-${index}`,
        name: typeof record.name === "string" ? record.name : "",
        description_html: typeof record.description_html === "string" ? record.description_html : "",
        priority: typeof record.priority === "string" ? record.priority : "none",
        state_id: typeof record.state_id === "string" ? record.state_id : "",
        module_id: typeof record.module_id === "string" ? record.module_id : "",
        include: true,
      };
    })
    .filter((draft) => draft.name.trim().length > 0);
}

/** One proposed module in a `create_modules` batch, as edited on the card. */
type ModuleDraft = {
  id: string;
  name: string;
  description: string;
  status: string;
  lead_id: string;
  member_ids: string[];
  start_date: string;
  target_date: string;
  include: boolean;
};

function moduleDrafts(action: Action): ModuleDraft[] {
  const raw = action.arguments.items;
  if (!Array.isArray(raw)) return [];
  return raw
    .map((item, index) => {
      const record = (item ?? {}) as Record<string, unknown>;
      return {
        id: `module-${index}`,
        name: typeof record.name === "string" ? record.name : "",
        description: typeof record.description === "string" ? record.description : "",
        status: typeof record.status === "string" ? record.status : "planned",
        lead_id: typeof record.lead_id === "string" ? record.lead_id : "",
        member_ids: Array.isArray(record.member_ids)
          ? record.member_ids.filter((member): member is string => typeof member === "string")
          : [],
        start_date: typeof record.start_date === "string" ? record.start_date : "",
        target_date: typeof record.target_date === "string" ? record.target_date : "",
        include: true,
      };
    })
    .filter((draft) => draft.name.trim().length > 0);
}

/** The translation function the copilot components pass around (from ``useTranslation``). */
type TTranslator = (key: string, params?: Record<string, unknown>) => string;

function actionStatusText(t: TTranslator, action: Action): string {
  if (action.status === "approved") return t("copilot.actions.approved_and_applied");
  if (action.status === "rejected") return t("copilot.actions.rejected");
  if (action.status === "expired") return t("copilot.actions.expired_unanswered");
  if (action.status === "skipped") return t("copilot.actions.skipped");
  if (action.status === "failed") return action.error ?? t("copilot.actions.could_not_apply");
  return "";
}

const statusLabel = (t: TTranslator, status: TAICopilotCardStatus): string =>
  ({
    waiting: t("copilot.actions.waiting"),
    pending: t("copilot.actions.applying"),
    approved: t("copilot.actions.approved"),
    rejected: t("copilot.actions.rejected_short"),
    failed: t("copilot.actions.failed"),
    expired: t("copilot.actions.expired"),
    skipped: t("copilot.actions.skipped_short"),
  })[status];

/** Remaining time until a pending card expires, or null when already past. */
function remainingMs(proposedAt: string | undefined, now: number): number | null {
  if (!proposedAt) return null;
  const parsed = Date.parse(proposedAt);
  if (Number.isNaN(parsed)) return null;
  return parsed + CARD_EXPIRY_MS - now;
}

/** "23h 59m" style countdown, ticking once a second while the card is pending. */
function Countdown(props: { proposedAt?: string }) {
  const { t } = useTranslation();
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, []);
  const remaining = remainingMs(props.proposedAt, now);
  if (remaining === null || remaining <= 0) return null;
  const totalMinutes = Math.floor(remaining / 60_000);
  const hours = Math.floor(totalMinutes / 60);
  const minutes = totalMinutes % 60;
  const label = hours > 0 ? `${hours}h ${minutes}m` : `${minutes}m`;
  return <span className="text-caption-sm-regular text-tertiary">{t("copilot.actions.expires_in", { label })}</span>;
}

export const CopilotActions = observer(function CopilotActions(props: { workspaceSlug: string; actions: Action[] }) {
  const { workspaceSlug, actions } = props;
  const { approve, reject, skip, repropose, undo, redo, isApplyingDecision } = useCopilot();
  // While a continuation is applying the previous decisions, the remaining
  // Approve/Reject buttons are disabled so a racing click cannot settle a card
  // against a turn that is already mid-execution.
  const disabled = isApplyingDecision;

  // A card the user has decided on but the server has not yet applied is
  // "pending": it renders as settled (with an "Applying…" label) rather than as
  // an actionable card, so an approve click can never turn a card "approved"
  // before the write has actually run.
  const pending = actions.filter((action) => action.status === "waiting");
  const settled = actions.filter((action) => action.status !== "waiting");

  return (
    <div className="flex flex-col gap-2">
      {settled.map((action) => (
        <SettledActionCard
          key={action.id}
          workspaceSlug={workspaceSlug}
          action={action}
          onRepropose={repropose}
          onUndo={undo}
          onRedo={redo}
        />
      ))}

      {pending.length === 1 &&
        (pending[0].tool === "create_work_items" ? (
          <CreateWorkItemsCard
            workspaceSlug={workspaceSlug}
            action={pending[0]}
            onApprove={approve}
            onReject={reject}
            disabled={disabled}
          />
        ) : pending[0].tool === "create_modules" ? (
          <CreateModulesCard
            workspaceSlug={workspaceSlug}
            action={pending[0]}
            onApprove={approve}
            onReject={reject}
            disabled={disabled}
          />
        ) : pending[0].tool === "move_work_items" ? (
          <MoveWorkItemsCard
            workspaceSlug={workspaceSlug}
            action={pending[0]}
            onApprove={approve}
            onReject={reject}
            disabled={disabled}
          />
        ) : pending[0].tool === "update_work_items" ? (
          <UpdateWorkItemsCard
            workspaceSlug={workspaceSlug}
            action={pending[0]}
            onApprove={approve}
            onReject={reject}
            disabled={disabled}
          />
        ) : pending[0].tool === "archive_work_items" || pending[0].tool === "delete_work_items" ? (
          <BulkDestroyWorkItemsCard
            workspaceSlug={workspaceSlug}
            action={pending[0]}
            onApprove={approve}
            onReject={reject}
            disabled={disabled}
          />
        ) : pending[0].tool === "restore_work_item_description" ? (
          <RestoreDescriptionCard
            workspaceSlug={workspaceSlug}
            action={pending[0]}
            onApprove={approve}
            onReject={reject}
            disabled={disabled}
          />
        ) : (
          <SimpleActionCard
            workspaceSlug={workspaceSlug}
            action={pending[0]}
            onApprove={approve}
            onReject={reject}
            disabled={disabled}
          />
        ))}

      {pending.length > 1 && (
        <BatchActionsCard
          workspaceSlug={workspaceSlug}
          actions={pending}
          onApprove={approve}
          onReject={reject}
          onSkip={skip}
          disabled={disabled}
        />
      )}
    </div>
  );
});

/** The template tools whose result carries a generation run to review. */
const GENERATION_TOOLS = new Set([
  "create_document_from_template",
  "fill_empty_sections",
  "regenerate_template_section",
]);

/**
 * The "Open review" link for a Copilot-started generation run: the tool result
 * carries the run id and a review target (the work item or page), and the link
 * navigates there so its banner opens the generation window on that run.
 */
function CopilotGenerationReviewLink(props: {
  workspaceSlug: string;
  tool: string;
  result: Record<string, unknown>;
  arguments?: Record<string, unknown>;
}) {
  const { workspaceSlug, tool, result, arguments: args } = props;
  const projectStore = useProject();
  const { projectId: routeProjectId } = useRouterParams();
  const projectRef = typeof args?.project_id === "string" ? args.project_id : undefined;
  const projectId = resolveProjectId(
    projectRef,
    routeProjectId,
    projectStore.getProjectById,
    projectStore.getProjectByIdentifier
  );
  const generationId = typeof result.generation_id === "string" ? result.generation_id : "";
  const targetId = typeof result.id === "string" ? result.id : "";
  const kind = typeof result.kind === "string" ? result.kind : "";
  if (!generationId || !GENERATION_TOOLS.has(tool) || !targetId || !projectId) return null;
  const entity = kind === "page" ? "pages" : "issues";
  return (
    <Link
      to={`/${workspaceSlug}/projects/${projectId}/${entity}/${targetId}`}
      className="w-fit text-caption-sm-medium text-accent-primary hover:underline"
      data-testid="copilot-generation-review-link"
    >
      Open review
    </Link>
  );
}

function SettledActionCard(props: {
  workspaceSlug: string;
  action: Action;
  onRepropose: (workspaceSlug: string, actionId: string) => void;
  onUndo: (workspaceSlug: string, actionId: string) => void;
  onRedo: (workspaceSlug: string, actionId: string) => void;
}) {
  const { workspaceSlug, action, onRepropose, onUndo, onRedo } = props;
  const { t } = useTranslation();
  const destructive = DESTRUCTIVE_ACTIONS.has(action.tool);
  const [expanded, setExpanded] = useState(false);
  return (
    <div
      className={cn(
        "w-full rounded-md border p-3",
        destructive ? "border-danger-strong bg-danger-subtle/50" : "border-subtle"
      )}
    >
      <button
        type="button"
        onClick={() => setExpanded((value) => !value)}
        className="flex w-full items-start justify-between gap-2 text-left"
      >
        <span className="text-body-sm-medium text-primary">{action.description}</span>
        <span
          className={cn(
            "shrink-0 rounded-full px-2 py-0.5 text-caption-sm-medium",
            action.status === "approved" && "bg-accent-subtle text-primary",
            action.status === "failed" && "bg-danger-subtle text-danger-primary",
            action.status === "rejected" && "bg-layer-2 text-tertiary",
            action.status === "expired" && "bg-layer-2 text-tertiary"
          )}
        >
          {statusLabel(t, action.status)}
        </span>
      </button>
      {expanded && (
        <div className="mt-2">
          <p
            className={cn(
              "text-caption-sm-regular",
              action.status === "failed" ? "text-danger-primary" : "text-tertiary"
            )}
          >
            {actionStatusText(t, action)}
          </p>
          {action.result && action.status === "approved" && (
            <CopilotActionResultView
              workspaceSlug={workspaceSlug}
              tool={action.tool}
              result={action.result}
              arguments={action.arguments}
            />
          )}
        </div>
      )}
      {action.status === "expired" && (
        <div className="mt-2 flex items-center gap-2">
          <Button
            variant="secondary"
            size="md"
            stretch="auto"
            label={t("copilot.actions.repropose")}
            onClick={() => void onRepropose(workspaceSlug, action.id)}
          />
        </div>
      )}
      {action.status === "approved" && action.applied && action.undoable && (
        <div className="mt-2 flex items-center gap-2">
          {action.undone ? (
            <Button
              variant="secondary"
              size="md"
              stretch="auto"
              label={t("copilot.actions.redo")}
              onClick={() => void onRedo(workspaceSlug, action.id)}
            />
          ) : (
            <Button
              variant="secondary"
              size="md"
              stretch="auto"
              label={t("copilot.actions.undo")}
              onClick={() => void onUndo(workspaceSlug, action.id)}
            />
          )}
          {action.undone && (
            <span className="text-caption-sm-regular text-tertiary">{t("copilot.actions.undone")}</span>
          )}
        </div>
      )}
      {action.status === "approved" && action.result && (
        <div className="mt-2 flex items-center gap-2">
          <CopilotGenerationReviewLink
            workspaceSlug={workspaceSlug}
            tool={action.tool}
            result={action.result}
            arguments={action.arguments}
          />
        </div>
      )}
    </div>
  );
}

type RejectHandler = (workspaceSlug: string, actionId: string, note?: string) => void;

/** Approve/Reject controls shared by the pending cards, with an optional note on reject. */
function RejectControl(props: { onReject: (note?: string) => void; disabled?: boolean }) {
  const { t } = useTranslation();
  const [askingNote, setAskingNote] = useState(false);
  const [note, setNote] = useState("");
  if (!askingNote) {
    return (
      <Button
        variant="secondary"
        size="md"
        stretch="auto"
        label={t("copilot.actions.reject")}
        disabled={props.disabled}
        onClick={() => setAskingNote(true)}
      />
    );
  }
  return (
    <div className="flex grow items-center gap-1">
      <input
        type="text"
        value={note}
        onChange={(event) => setNote(event.target.value)}
        onKeyDown={(event) => {
          // Esc clears the note first, then blurs; it never closes the whole
          // panel from inside the input.
          if (event.key === "Escape") {
            event.stopPropagation();
            if (note) setNote("");
            else event.currentTarget.blur();
          }
        }}
        placeholder={t("copilot.actions.why_optional")}
        aria-label={t("copilot.actions.rejection_note")}
        className="min-w-0 grow rounded-sm border border-subtle bg-layer-2 px-2 py-1 text-caption-sm-regular text-primary outline-none focus:border-accent-strong"
      />
      <Button
        variant="secondary"
        size="md"
        stretch="auto"
        label={t("copilot.actions.confirm")}
        disabled={props.disabled}
        onClick={() => {
          const value = note;
          setNote("");
          setAskingNote(false);
          props.onReject(value.trim() || undefined);
        }}
      />
    </div>
  );
}

/**
 * `restore_work_item_description` — a description revert. The whole card is the
 * before/after text diff (the live body against the saved version's body, plus
 * where the version came from), so nobody approves an overwrite they cannot
 * read. There is nothing to edit: the proposal names one version to put back.
 */
const RestoreDescriptionCard = observer(function RestoreDescriptionCard(props: {
  workspaceSlug: string;
  action: Action;
  onApprove: (workspaceSlug: string, actionId: string, argumentsOverride?: Record<string, unknown>) => void;
  onReject: RejectHandler;
  disabled?: boolean;
}) {
  const { workspaceSlug, action, onApprove, onReject, disabled } = props;
  const { t } = useTranslation();
  const { alwaysShowDiffs } = useCopilot();
  const destructive = DESTRUCTIVE_ACTIONS.has(action.tool);

  return (
    <div
      className={cn(
        "w-full rounded-md border p-3",
        destructive ? "border-danger-strong bg-danger-subtle/50" : "border-subtle"
      )}
    >
      {destructive && (
        <p className="mb-1 flex items-center gap-1.5 text-caption-md-medium text-danger-primary">
          <span aria-hidden>⚠</span> {t("copilot.actions.this_cannot_be_undone")}
        </p>
      )}
      <p className="text-body-sm-medium text-primary">{action.description}</p>
      {action.preview_diff && alwaysShowDiffs && <PreviewDiff diff={action.preview_diff} />}
      <div className="mt-2 flex items-center gap-2">
        <Button
          variant={destructive ? "danger" : "primary"}
          size="md"
          stretch="auto"
          label={destructive ? t("copilot.actions.approve_anyway") : t("copilot.actions.approve")}
          disabled={disabled}
          onClick={() => void onApprove(workspaceSlug, action.id)}
        />
        <RejectControl disabled={disabled} onReject={(note) => onReject(workspaceSlug, action.id, note)} />
      </div>
      <div className="mt-1">
        <Countdown proposedAt={action.proposed_at} />
      </div>
    </div>
  );
});

function SimpleActionCard(props: {
  workspaceSlug: string;
  action: Action;
  onApprove: (workspaceSlug: string, actionId: string, argumentsOverride?: Record<string, unknown>) => void;
  onReject: RejectHandler;
  disabled?: boolean;
}) {
  const { workspaceSlug, action, onApprove, onReject, disabled } = props;
  const { t } = useTranslation();
  const destructive = DESTRUCTIVE_ACTIONS.has(action.tool);
  return (
    <div
      className={cn(
        "w-full rounded-md border p-3",
        destructive ? "border-danger-strong bg-danger-subtle/50" : "border-subtle"
      )}
    >
      {destructive && (
        <p className="mb-1 flex items-center gap-1.5 text-caption-md-medium text-danger-primary">
          <span aria-hidden>⚠</span> {t("copilot.actions.this_cannot_be_undone")}
        </p>
      )}
      <p className="text-body-sm-medium text-primary">{action.description}</p>
      <ActionDetails action={action} />
      <div className="mt-2 flex items-center gap-2">
        <Button
          variant={destructive ? "danger" : "primary"}
          size="md"
          stretch="auto"
          label={destructive ? t("copilot.actions.approve_anyway") : t("copilot.actions.approve")}
          disabled={disabled}
          onClick={() => void onApprove(workspaceSlug, action.id)}
        />
        <RejectControl disabled={disabled} onReject={(note) => onReject(workspaceSlug, action.id, note)} />
      </div>
      <div className="mt-1">
        <Countdown proposedAt={action.proposed_at} />
      </div>
    </div>
  );
}

/** Split ``before``/``after`` prose into added/removed words for a text diff. */
function wordDiff(before: string, after: string): { removed: string; added: string } {
  const beforeWords = before.split(/(\s+)/);
  const afterWords = after.split(/(\s+)/);
  const beforeSet = new Set(beforeWords);
  const afterSet = new Set(afterWords);
  return {
    removed: beforeWords.filter((word) => !afterSet.has(word)).join(""),
    added: afterWords.filter((word) => !beforeSet.has(word)).join(""),
  };
}

/** A single before → after row for one field. Prose renders as a word diff. */
function DiffRow(props: { field: TCopilotDiffField }) {
  const { field } = props;
  if (field.is_text) {
    const { removed, added } = wordDiff(field.before, field.after);
    return (
      <div className="grid grid-cols-[6rem_1fr] gap-2 px-2 py-1">
        <span className="text-caption-sm-regular text-tertiary capitalize">{field.field}</span>
        <span className="min-w-0 text-caption-sm-regular text-secondary">
          {removed && <del className="text-danger-primary">{removed}</del>}
          {removed && added ? " " : ""}
          {added && <ins className="text-primary no-underline">{added}</ins>}
        </span>
      </div>
    );
  }
  return (
    <div className="grid grid-cols-[8rem_1fr_1fr] gap-2 px-2 py-1">
      <span className="text-caption-sm-regular text-tertiary capitalize">{field.field}</span>
      <span className="min-w-0 truncate text-caption-sm-regular text-tertiary line-through">{field.before || "—"}</span>
      <span className="min-w-0 truncate text-caption-sm-regular text-primary">→ {field.after || "—"}</span>
    </div>
  );
}

/** The readable before/after table for one item, or a shared single-item view. */
function DiffFieldList(props: { fields: TCopilotDiffField[] }) {
  if (!props.fields.length) return null;
  return (
    <div className="mt-1 divide-y divide-subtle rounded-sm bg-layer-2">
      {props.fields.map((field) => (
        <DiffRow key={field.field} field={field} />
      ))}
    </div>
  );
}

const BULK_DIFF_ITEM_CAP = 10;

/**
 * Tools whose preview is about one thing, so the card shows that thing's
 * before/after rows directly: a single work item, a project's settings, a
 * move of one item into another project, or one description revert.
 */
const SINGLE_ITEM_DIFF_TOOLS = new Set<TCopilotPreviewDiff["tool"]>([
  "update_work_item",
  "update_project",
  "move_work_items_to_project",
  "restore_work_item_description",
]);

/** One status group on a conversion card: a label and its sections. */
function ConversionGroup(props: { title: string; tone: "ok" | "warn" | "danger"; items: string[] }) {
  const { title, tone, items } = props;
  if (!items.length) return null;
  return (
    <div className="mt-1">
      <p
        className={cn(
          "text-caption-sm-medium",
          tone === "ok" && "text-secondary",
          tone === "warn" && "text-tertiary",
          tone === "danger" && "text-danger-primary"
        )}
      >
        {title}
      </p>
      <ul className="ml-3 list-disc text-caption-sm-regular text-secondary">
        {items.map((item) => (
          <li key={item}>{item}</li>
        ))}
      </ul>
    </div>
  );
}

/**
 * The per-section outcome of a ``convert_to_template`` proposal: which sections
 * are complete, which are partly blank (and what is missing), which failed (and
 * why), what is kept under "Previous description", and the open questions left
 * for a person. Rendered alongside the before/after diff, never instead of it.
 */
function ConversionStatus(props: { diff: TCopilotPreviewDiff }) {
  const { diff } = props;
  const { t } = useTranslation();
  const filled = diff.filled ?? [];
  const partial = diff.partial ?? [];
  const failed = diff.failed ?? [];
  const preserved = diff.preserved ?? [];
  const openItems = diff.open_items ?? [];
  const keptFromDocument = diff.kept_from_document ?? [];
  if (!filled.length && !partial.length && !failed.length && !preserved.length && !openItems.length) return null;
  return (
    <div className="mt-1 rounded-sm bg-layer-2 px-2 py-1" data-testid="conversion-status">
      {diff.summary && <p className="text-caption-sm-regular text-primary">{diff.summary}</p>}
      <ConversionGroup
        title={t("copilot.actions.conversion_filled_count", { count: filled.length })}
        tone="ok"
        items={filled.map((heading) => t("copilot.actions.conversion_filled_section", { heading }))}
      />
      <ConversionGroup
        title={t("copilot.actions.conversion_partial")}
        tone="warn"
        items={partial.map((row) =>
          t("copilot.actions.conversion_partial_section", {
            heading: row.heading,
            missing: (row.missing ?? []).join(", "),
          })
        )}
      />
      <ConversionGroup
        title={t("copilot.actions.conversion_failed")}
        tone="danger"
        items={failed.map((row) =>
          t("copilot.actions.conversion_failed_section", { heading: row.heading, error: row.error })
        )}
      />
      {keptFromDocument.length > 0 && (
        <p className="mt-1 text-caption-sm-regular text-tertiary">
          {t("copilot.actions.conversion_kept_from_document")}: {keptFromDocument.join(", ")}
        </p>
      )}
      {preserved.length > 0 && (
        <div className="mt-1">
          <p className="text-caption-sm-medium text-secondary">{t("copilot.actions.conversion_preserved")}</p>
          <ul className="ml-3 list-disc text-caption-sm-regular text-tertiary">
            {preserved.map((item) => (
              <li key={`${item.kind}-${item.label}`}>
                {t("copilot.actions.conversion_preserved_item", { kind: item.kind, label: item.label })}
              </li>
            ))}
          </ul>
        </div>
      )}
      {openItems.length > 0 && (
        <div className="mt-1">
          <p className="text-caption-sm-medium text-secondary">{t("copilot.actions.conversion_open_items")}</p>
          <ul className="ml-3 list-disc text-caption-sm-regular text-tertiary">
            {openItems.map((item) => (
              <li key={`${item.section ?? ""}-${item.question}`}>
                {item.section
                  ? t("copilot.actions.conversion_open_item_in_section", {
                      question: item.question,
                      section: item.section,
                    })
                  : item.question}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

/**
 * The status of one document in a bulk conversion: converted, converted with its
 * old text kept below "Previous description", refused because it changed since
 * the card, or nothing to convert. Rendered on each row so one refused item is
 * never lost inside a batch total.
 */
const CONVERSION_STATUS_TONE: Record<string, "ok" | "warn" | "danger"> = {
  converted: "ok",
  converted_with_old_text: "warn",
  needs_rerun: "danger",
  empty: "warn",
  failed: "danger",
};

function ConversionItemStatus(props: { status?: string; keepsOldText: boolean }) {
  const { status, keepsOldText } = props;
  const { t } = useTranslation();
  if (!status) return null;
  const tone = CONVERSION_STATUS_TONE[status] ?? "warn";
  const key = status === "converted" && keepsOldText ? "converted_with_old_text" : status;
  const label = t(`copilot.actions.conversion_item_${key}`);
  return (
    <span
      className={cn(
        "ml-2 inline rounded-full px-1.5 py-0.5 text-caption-sm-regular",
        tone === "ok" && "bg-accent-subtle text-primary",
        tone === "warn" && "bg-layer-2 text-tertiary",
        tone === "danger" && "bg-danger-subtle text-danger-primary"
      )}
    >
      {label === `copilot.actions.conversion_item_${key}` ? status : label}
    </span>
  );
}

/**
 * The readable diff for an ``update_work_item(s)`` proposal. A single item shows
 * one field list; a bulk update shows per-item rows, collapsing past ten and
 * summarising the rest as a count per field ("priority: 14 items medium → high").
 */
function PreviewDiff(props: { diff: TCopilotPreviewDiff }) {
  const { diff } = props;
  const { t } = useTranslation();
  const [expanded, setExpanded] = useState(false);

  // A rule proposal previews a dry run, not a field diff: the trigger's own
  // count, in the sentence the server computed.
  if (diff.rule_preview) {
    const preview = diff.rule_preview;
    return (
      <div className="mt-1 rounded-sm bg-layer-2 px-2 py-1">
        <div className="flex items-center gap-1 text-caption-sm-regular text-secondary">
          <span className="font-medium">{t("copilot.actions.dry_run")}</span>
          <span>{preview.summary}</span>
        </div>
        <ul className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-caption-sm-regular text-tertiary">
          {(preview.per_event ?? []).map((row) => (
            <li key={row.event}>
              {row.label}: {row.count}
            </li>
          ))}
        </ul>
      </div>
    );
  }

  // A template write's preview (create_document_from_template, fill_empty_sections,
  // apply_template, regenerate_template_section, edit_template_*) carries its
  // sections and a plain before/after, not per-item rows. Show those, never
  // crash on a missing ``items``.
  if (!Array.isArray(diff.items)) {
    if (!diff.sections && diff.before === undefined && diff.after === undefined) return null;
    return (
      <div className="mt-1 rounded-sm bg-layer-2 px-2 py-1">
        {diff.template && (
          <p className="text-caption-sm-regular text-tertiary">
            {t("copilot.actions.conversion_template", { template: diff.template })}
          </p>
        )}
        {diff.sections && diff.sections.length > 0 && (
          <p className="text-caption-sm-regular text-secondary">{diff.sections.join(" · ")}</p>
        )}
        {diff.after !== undefined && (
          <DiffRow
            field={{ field: "description", before: diff.before ?? "", after: diff.after ?? "", is_text: true }}
          />
        )}
      </div>
    );
  }

  // A single-field change (one work item, a project's settings, a cross-project
  // move of one item) shows just its before/after rows.
  if (SINGLE_ITEM_DIFF_TOOLS.has(diff.tool)) {
    const item = diff.items[0];
    if (!item) return null;
    return <DiffFieldList fields={item.fields} />;
  }

  // Bulk: aggregate the "same change applied everywhere" case into one summary
  // row per field, then list per-item rows (collapsed past the cap). A row that
  // carries prose (one template applied to each item's description) renders
  // through DiffRow, so no before/after text is forced onto one line.
  const visible = expanded ? diff.items : diff.items.slice(0, BULK_DIFF_ITEM_CAP);
  const hiddenCount = diff.count - diff.items.length;
  const first = diff.items[0];
  const conversion = diff.tool === "convert_to_template";
  const manyConversion = diff.tool === "convert_to_template_to_many";
  // The bulk conversion's per-item status lives on each row object, keyed by the
  // same identifier the row is drawn with.
  const rowStatus = new Map(diff.items.map((row) => [row.identifier, row]));
  return (
    <div className="mt-1">
      {(conversion || manyConversion) && (
        <>
          {diff.template && (
            <p className="text-caption-sm-regular text-tertiary">
              {t("copilot.actions.conversion_template", { template: diff.template })}
            </p>
          )}
          {manyConversion ? (
            diff.summary && <p className="text-caption-sm-regular text-primary">{diff.summary}</p>
          ) : (
            <ConversionStatus diff={diff} />
          )}
        </>
      )}
      {first && diff.items.length > 1 && <DiffFieldList fields={first.fields} />}
      <ul className="mt-1 divide-y divide-subtle rounded-sm bg-layer-2">
        {visible.map((item) => {
          const status = rowStatus.get(item.identifier);
          return (
            <li key={item.identifier} className="px-2 py-1">
              <span className="text-caption-sm-medium text-secondary">{item.identifier}</span>
              {manyConversion && (
                <ConversionItemStatus status={status?.status} keepsOldText={Boolean(status?.keeps_old_text)} />
              )}
              {item.fields.some((field) => field.is_text) ? (
                <div className="mt-0.5 pl-2">
                  {item.fields.map((field) => (
                    <DiffRow key={field.field} field={field} />
                  ))}
                </div>
              ) : (
                item.fields.map((field) => (
                  <span key={field.field} className="ml-2 inline text-caption-sm-regular text-tertiary">
                    {field.field}: {field.before || "—"} → {field.after || "—"}
                  </span>
                ))
              )}
            </li>
          );
        })}
      </ul>
      {(hiddenCount > 0 || diff.items.length > BULK_DIFF_ITEM_CAP) && (
        <button
          type="button"
          onClick={() => setExpanded((value) => !value)}
          className="mt-1 text-caption-sm-regular text-tertiary underline hover:text-primary"
        >
          {expanded ? "Show fewer" : `Show all ${diff.count} items`}
        </button>
      )}
    </div>
  );
}

/**
 * The details for one card. When the server computed a ``preview_diff`` and the
 * user has diffs on (the default), it renders the readable before/after table
 * and tucks the raw arguments behind a "technical details" toggle; otherwise it
 * shows the raw JSON as before.
 */
function ActionDetails(props: { action: Action }) {
  const { action } = props;
  const { t } = useTranslation();
  const { alwaysShowDiffs } = useCopilot();
  const diff = action.preview_diff;

  if (diff && alwaysShowDiffs) {
    return (
      <div className="mt-1">
        <PreviewDiff diff={diff} />
        <details className="mt-1">
          <summary className="cursor-pointer text-caption-sm-regular text-tertiary">Technical details</summary>
          <pre className="mt-1 max-h-40 overflow-auto rounded-sm bg-layer-2 p-2 text-caption-sm-regular text-secondary">
            {JSON.stringify(action.arguments, null, 2)}
          </pre>
        </details>
      </div>
    );
  }

  return (
    <details className="mt-1">
      <summary className="cursor-pointer text-caption-sm-regular text-tertiary">{t("copilot.actions.details")}</summary>
      <pre className="mt-1 max-h-40 overflow-auto rounded-sm bg-layer-2 p-2 text-caption-sm-regular text-secondary">
        {JSON.stringify(action.arguments, null, 2)}
      </pre>
    </details>
  );
}

/**
 * `create_work_items` — the editable body: a choice between sub-items and
 * separate items (only when there is a source work item) plus one titled item
 * per proposal. It reports the final arguments (`mode` + `items` over the
 * original arguments) through `onChange` and whether anything is still included
 * through `onValidityChange`, so the single card and each batch row share one form.
 */
const CreateWorkItemsForm = observer(function CreateWorkItemsForm(props: {
  workspaceSlug: string;
  action: Action;
  onChange: (override: Record<string, unknown>) => void;
  onValidityChange?: (valid: boolean) => void;
}) {
  const { workspaceSlug, action, onChange, onValidityChange } = props;
  const { t } = useTranslation();
  const { editForms, setEditFormDraft } = useCopilot();
  const storedDraft = editForms[action.id]?.draft;
  const source = typeof action.arguments.source_identifier === "string" ? action.arguments.source_identifier : "";
  const projectId = typeof action.arguments.project_id === "string" ? action.arguments.project_id : "";
  const { fetchProjectStates, getProjectStates } = useProjectState();
  const { fetchModules, getProjectModuleIds, getModuleNameById } = useModule();
  const states = getProjectStates(projectId || null);
  const moduleIds = projectId ? (getProjectModuleIds(projectId) ?? []) : [];
  const [mode, setMode] = useState<"separate" | "sub_items">(() =>
    storedDraft?.mode === "sub_items" ? "sub_items" : action.arguments.mode === "sub_items" ? "sub_items" : "separate"
  );
  const [drafts, setDrafts] = useState<WorkItemDraft[]>(() =>
    Array.isArray(storedDraft?.items) ? (storedDraft.items as WorkItemDraft[]) : itemDrafts(action)
  );

  useEffect(() => {
    if (projectId && workspaceSlug) void fetchProjectStates(workspaceSlug, projectId);
  }, [projectId, workspaceSlug, fetchProjectStates]);

  useEffect(() => {
    if (projectId && workspaceSlug) void fetchModules(workspaceSlug, projectId);
  }, [projectId, workspaceSlug, fetchModules]);

  const updateDraft = (id: string, patch: Partial<WorkItemDraft>) =>
    setDrafts((previous) => previous.map((draft) => (draft.id === id ? { ...draft, ...patch } : draft)));

  useEffect(() => {
    const items = drafts
      .filter((draft) => draft.include && draft.name.trim().length > 0)
      .map((draft) => {
        const item: Record<string, unknown> = { name: draft.name.trim(), priority: draft.priority };
        if (draft.description_html) item.description_html = draft.description_html;
        if (draft.state_id) item.state_id = draft.state_id;
        if (draft.module_id) item.module_id = draft.module_id;
        return item;
      });
    onChange({ ...action.arguments, mode, items });
    onValidityChange?.(drafts.some((draft) => draft.include && draft.name.trim().length > 0));
    setEditFormDraft(action.id, { mode, items: drafts });
  }, [mode, drafts, action, onChange, onValidityChange, setEditFormDraft]);

  return (
    <div>
      {source && (
        <div className="flex flex-wrap items-center gap-1 text-caption-sm-regular">
          <span className="text-tertiary">{t("copilot.actions.create_as")}</span>
          <button
            type="button"
            onClick={() => setMode("separate")}
            aria-pressed={mode === "separate"}
            className={cn(
              "rounded-sm border px-2 py-1",
              mode === "separate" ? "border-accent-strong bg-accent-subtle text-primary" : "border-subtle text-tertiary"
            )}
          >
            {t("copilot.actions.separate_items")}
          </button>
          <button
            type="button"
            onClick={() => setMode("sub_items")}
            aria-pressed={mode === "sub_items"}
            className={cn(
              "rounded-sm border px-2 py-1",
              mode === "sub_items"
                ? "border-accent-strong bg-accent-subtle text-primary"
                : "border-subtle text-tertiary"
            )}
          >
            {t("copilot.actions.sub_items_of", { source })}
          </button>
        </div>
      )}

      <ul className="mt-2 flex flex-col gap-2">
        {drafts.map((draft) => (
          <li key={draft.id} className={cn("rounded-sm border border-subtle p-2", !draft.include && "opacity-50")}>
            <div className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={draft.include}
                onChange={(event) => updateDraft(draft.id, { include: event.target.checked })}
              />
              <input
                type="text"
                value={draft.name}
                aria-label={t("copilot.actions.title")}
                onChange={(event) => updateDraft(draft.id, { name: event.target.value })}
                className="min-w-0 grow rounded-sm border border-subtle bg-layer-2 px-2 py-1 text-body-sm-regular text-primary outline-none focus:border-accent-strong"
              />
            </div>
            <div className="mt-1 grid grid-cols-2 gap-2">
              <label className="flex items-center gap-1 text-caption-sm-regular text-tertiary">
                {t("copilot.actions.priority")}
                <select
                  value={draft.priority}
                  onChange={(event) => updateDraft(draft.id, { priority: event.target.value })}
                  className="grow rounded-sm border border-subtle bg-layer-2 px-1 py-1 text-caption-sm-regular text-primary"
                >
                  {PRIORITIES.map((priority) => (
                    <option key={priority} value={priority}>
                      {priority}
                    </option>
                  ))}
                </select>
              </label>
              <label className="flex items-center gap-1 text-caption-sm-regular text-tertiary">
                {t("copilot.actions.state")}
                <select
                  value={draft.state_id}
                  onChange={(event) => updateDraft(draft.id, { state_id: event.target.value })}
                  className="grow rounded-sm border border-subtle bg-layer-2 px-1 py-1 text-caption-sm-regular text-primary"
                >
                  <option value="">{t("copilot.actions.default")}</option>
                  {(states ?? []).map((state) => (
                    <option key={state.id} value={state.id}>
                      {state.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="flex items-center gap-1 text-caption-sm-regular text-tertiary">
                {t("copilot.actions.module")}
                <select
                  value={draft.module_id}
                  onChange={(event) => updateDraft(draft.id, { module_id: event.target.value })}
                  className="grow rounded-sm border border-subtle bg-layer-2 px-1 py-1 text-caption-sm-regular text-primary"
                >
                  <option value="">{t("copilot.actions.none")}</option>
                  {moduleIds.map((moduleId) => (
                    <option key={moduleId} value={moduleId}>
                      {getModuleNameById(moduleId) || moduleId}
                    </option>
                  ))}
                </select>
              </label>
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
});

/**
 * `create_modules` — the editable body: one titled module per proposal with
 * name, description, status, lead, members and dates. Reports the final
 * arguments (`items` over the original arguments) through `onChange` and whether
 * anything is still included through `onValidityChange`.
 */
const CreateModulesForm = observer(function CreateModulesForm(props: {
  workspaceSlug: string;
  action: Action;
  onChange: (override: Record<string, unknown>) => void;
  onValidityChange?: (valid: boolean) => void;
}) {
  const { workspaceSlug, action, onChange, onValidityChange } = props;
  const { t } = useTranslation();
  const { editForms, setEditFormDraft } = useCopilot();
  const storedDraft = editForms[action.id]?.draft;
  const projectId = typeof action.arguments.project_id === "string" ? action.arguments.project_id : "";
  const {
    getUserDetails,
    project: { getProjectMemberIds, fetchProjectMembers },
  } = useMember();
  const [drafts, setDrafts] = useState<ModuleDraft[]>(() =>
    Array.isArray(storedDraft?.items) ? (storedDraft.items as ModuleDraft[]) : moduleDrafts(action)
  );

  useEffect(() => {
    if (projectId && workspaceSlug) void fetchProjectMembers(workspaceSlug, projectId);
  }, [projectId, workspaceSlug, fetchProjectMembers]);

  const memberIds = projectId ? (getProjectMemberIds(projectId, false) ?? []) : [];
  const memberLabel = (id: string) => getUserDetails(id)?.display_name ?? id;

  const updateDraft = (id: string, patch: Partial<ModuleDraft>) =>
    setDrafts((previous) => previous.map((draft) => (draft.id === id ? { ...draft, ...patch } : draft)));

  const toggleMember = (id: string, memberId: string, selected: boolean) =>
    setDrafts((previous) =>
      previous.map((draft) =>
        draft.id === id
          ? {
              ...draft,
              member_ids: selected
                ? Array.from(new Set([...draft.member_ids, memberId]))
                : draft.member_ids.filter((existing) => existing !== memberId),
            }
          : draft
      )
    );

  useEffect(() => {
    const items = drafts
      .filter((draft) => draft.include && draft.name.trim().length > 0)
      .map((draft) => {
        const item: Record<string, unknown> = {
          name: draft.name.trim(),
          description: draft.description,
          status: draft.status,
          member_ids: draft.member_ids,
        };
        if (draft.lead_id) item.lead_id = draft.lead_id;
        if (draft.start_date) item.start_date = draft.start_date;
        if (draft.target_date) item.target_date = draft.target_date;
        return item;
      });
    onChange({ ...action.arguments, items });
    onValidityChange?.(drafts.some((draft) => draft.include && draft.name.trim().length > 0));
    setEditFormDraft(action.id, { items: drafts });
  }, [drafts, action, onChange, onValidityChange, setEditFormDraft]);

  return (
    <ul className="mt-2 flex flex-col gap-2">
      {drafts.map((draft) => (
        <li key={draft.id} className={cn("rounded-sm border border-subtle p-2", !draft.include && "opacity-50")}>
          <div className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={draft.include}
              onChange={(event) => updateDraft(draft.id, { include: event.target.checked })}
            />
            <input
              type="text"
              value={draft.name}
              aria-label={t("copilot.actions.title")}
              onChange={(event) => updateDraft(draft.id, { name: event.target.value })}
              className="min-w-0 grow rounded-sm border border-subtle bg-layer-2 px-2 py-1 text-body-sm-regular text-primary outline-none focus:border-accent-strong"
            />
          </div>
          <div className="mt-1 flex flex-col gap-2">
            <label className="flex flex-col gap-1 text-caption-sm-regular text-tertiary">
              {t("copilot.actions.description")}
              <textarea
                value={draft.description}
                aria-label={t("copilot.actions.description")}
                rows={2}
                onChange={(event) => updateDraft(draft.id, { description: event.target.value })}
                className="w-full rounded-sm border border-subtle bg-layer-2 px-2 py-1 text-caption-sm-regular text-primary outline-none focus:border-accent-strong"
              />
            </label>
            <div className="grid grid-cols-2 gap-2">
              <label className="flex items-center gap-1 text-caption-sm-regular text-tertiary">
                {t("copilot.actions.status")}
                <select
                  value={draft.status}
                  onChange={(event) => updateDraft(draft.id, { status: event.target.value })}
                  className="grow rounded-sm border border-subtle bg-layer-2 px-1 py-1 text-caption-sm-regular text-primary"
                >
                  {MODULE_STATUSES.map((status) => (
                    <option key={status} value={status}>
                      {status}
                    </option>
                  ))}
                </select>
              </label>
              <label className="flex items-center gap-1 text-caption-sm-regular text-tertiary">
                {t("copilot.actions.lead")}
                <select
                  value={draft.lead_id}
                  onChange={(event) => updateDraft(draft.id, { lead_id: event.target.value })}
                  className="grow rounded-sm border border-subtle bg-layer-2 px-1 py-1 text-caption-sm-regular text-primary"
                >
                  <option value="">{t("copilot.actions.none")}</option>
                  {memberIds.map((memberId) => (
                    <option key={memberId} value={memberId}>
                      {memberLabel(memberId)}
                    </option>
                  ))}
                </select>
              </label>
            </div>
            <div className="grid grid-cols-2 gap-2">
              <label className="flex items-center gap-1 text-caption-sm-regular text-tertiary">
                {t("copilot.actions.start_date")}
                <input
                  type="date"
                  value={draft.start_date}
                  aria-label={t("copilot.actions.start_date")}
                  onChange={(event) => updateDraft(draft.id, { start_date: event.target.value })}
                  className="grow rounded-sm border border-subtle bg-layer-2 px-1 py-1 text-caption-sm-regular text-primary"
                />
              </label>
              <label className="flex items-center gap-1 text-caption-sm-regular text-tertiary">
                {t("copilot.actions.target_date")}
                <input
                  type="date"
                  value={draft.target_date}
                  aria-label={t("copilot.actions.target_date")}
                  onChange={(event) => updateDraft(draft.id, { target_date: event.target.value })}
                  className="grow rounded-sm border border-subtle bg-layer-2 px-1 py-1 text-caption-sm-regular text-primary"
                />
              </label>
            </div>
            {memberIds.length > 0 && (
              <div className="flex flex-wrap gap-x-3 gap-y-1">
                {memberIds.map((memberId) => (
                  <label key={memberId} className="flex items-center gap-1 text-caption-sm-regular text-tertiary">
                    <input
                      type="checkbox"
                      checked={draft.member_ids.includes(memberId)}
                      onChange={(event) => toggleMember(draft.id, memberId, event.target.checked)}
                    />
                    {memberLabel(memberId)}
                  </label>
                ))}
              </div>
            )}
          </div>
        </li>
      ))}
    </ul>
  );
});

/**
 * `move_work_items` — the editable body: the target module selector. Reports the
 * final arguments (`target_module_id` over the original arguments) through
 * `onChange` and whether the move has a valid redirect target through
 * `onValidityChange`.
 */
const MoveWorkItemsForm = observer(function MoveWorkItemsForm(props: {
  workspaceSlug: string;
  action: Action;
  onChange: (override: Record<string, unknown>) => void;
  onValidityChange?: (valid: boolean) => void;
}) {
  const { workspaceSlug, action, onChange, onValidityChange } = props;
  const { t } = useTranslation();
  const { editForms, setEditFormDraft } = useCopilot();
  const storedDraft = editForms[action.id]?.draft;
  const projectId = typeof action.arguments.project_id === "string" ? action.arguments.project_id : "";
  const { fetchModules, getProjectModuleIds, getModuleNameById } = useModule();
  const moduleIds = projectId ? (getProjectModuleIds(projectId) ?? []) : [];
  const [targetModuleId, setTargetModuleId] = useState<string>(
    () =>
      (storedDraft?.target_module_id as string | undefined) ??
      (typeof action.arguments.target_module_id === "string" ? action.arguments.target_module_id : "")
  );

  useEffect(() => {
    if (projectId && workspaceSlug) void fetchModules(workspaceSlug, projectId);
  }, [projectId, workspaceSlug, fetchModules]);

  const sourceModuleId = typeof action.arguments.source_module_id === "string" ? action.arguments.source_module_id : "";
  const sourceLabel = getModuleNameById(sourceModuleId) || sourceModuleId || "…";

  useEffect(() => {
    onChange({ ...action.arguments, target_module_id: targetModuleId });
    onValidityChange?.(Boolean(targetModuleId) && targetModuleId !== sourceModuleId);
    setEditFormDraft(action.id, { target_module_id: targetModuleId });
  }, [targetModuleId, action, sourceModuleId, onChange, onValidityChange, setEditFormDraft]);

  return (
    <div className="mt-2 flex flex-col gap-2">
      <p className="text-caption-sm-regular text-tertiary">{t("copilot.actions.from", { source: sourceLabel })}</p>
      <label className="flex items-center gap-1 text-caption-sm-regular text-tertiary">
        {t("copilot.actions.to")}
        <select
          value={targetModuleId}
          onChange={(event) => setTargetModuleId(event.target.value)}
          className="grow rounded-sm border border-subtle bg-layer-2 px-1 py-1 text-caption-sm-regular text-primary"
        >
          {!moduleIds.includes(targetModuleId) && targetModuleId && (
            <option value={targetModuleId}>{getModuleNameById(targetModuleId) || targetModuleId}</option>
          )}
          {moduleIds
            .filter((moduleId) => moduleId !== sourceModuleId)
            .map((moduleId) => (
              <option key={moduleId} value={moduleId}>
                {getModuleNameById(moduleId) || moduleId}
              </option>
            ))}
        </select>
      </label>
    </div>
  );
});

/**
 * `update_work_items` — the editable body: the single change applied to every
 * matching item, editable before approval. Reports the final arguments (the
 * fields set, or deleted when reset to "unchanged") through `onChange`.
 */
const UpdateWorkItemsForm = observer(function UpdateWorkItemsForm(props: {
  workspaceSlug: string;
  action: Action;
  onChange: (override: Record<string, unknown>) => void;
  onValidityChange?: (valid: boolean) => void;
}) {
  const { workspaceSlug, action, onChange } = props;
  const { t } = useTranslation();
  const { editForms, setEditFormDraft } = useCopilot();
  const storedDraft = editForms[action.id]?.draft;
  const projectId = typeof action.arguments.project_id === "string" ? action.arguments.project_id : "";
  const { fetchProjectStates, getProjectStates } = useProjectState();
  const states = getProjectStates(projectId || null);
  // Field values seed from the per-proposal draft when it exists, so a remount
  // (for example the single card growing into a batch) re-opens with exactly
  // what the user already typed.
  const [priority, setPriority] = useState<string>(
    () =>
      (storedDraft?.priority as string | undefined) ??
      (typeof action.arguments.priority === "string" ? action.arguments.priority : "")
  );
  const [stateId, setStateId] = useState<string>(
    () =>
      (storedDraft?.state_id as string | undefined) ??
      (typeof action.arguments.state_id === "string" ? action.arguments.state_id : "")
  );
  const [startDate, setStartDate] = useState<string>(
    () =>
      (storedDraft?.start_date as string | undefined) ??
      (typeof action.arguments.start_date === "string" ? action.arguments.start_date : "")
  );
  const [targetDate, setTargetDate] = useState<string>(
    () =>
      (storedDraft?.target_date as string | undefined) ??
      (typeof action.arguments.target_date === "string" ? action.arguments.target_date : "")
  );

  useEffect(() => {
    if (projectId && workspaceSlug) void fetchProjectStates(workspaceSlug, projectId);
  }, [projectId, workspaceSlug, fetchProjectStates]);

  useEffect(() => {
    const next: Record<string, unknown> = { ...action.arguments };
    if (priority) next.priority = priority;
    else delete next.priority;
    if (stateId) next.state_id = stateId;
    else delete next.state_id;
    if (startDate) next.start_date = startDate;
    else delete next.start_date;
    if (targetDate) next.target_date = targetDate;
    else delete next.target_date;
    onChange(next);
    // Persist only the card-editable keys so the draft never carries unrelated
    // arguments (scope, identifiers, …) along for the ride.
    setEditFormDraft(action.id, { priority, state_id: stateId, start_date: startDate, target_date: targetDate });
  }, [priority, stateId, startDate, targetDate, action, onChange, setEditFormDraft]);

  return (
    <div className="mt-2 grid grid-cols-2 gap-2">
      <label className="flex items-center gap-1 text-caption-sm-regular text-tertiary">
        {t("copilot.actions.priority")}
        <select
          value={priority}
          onChange={(event) => setPriority(event.target.value)}
          className="grow rounded-sm border border-subtle bg-layer-2 px-1 py-1 text-caption-sm-regular text-primary"
        >
          <option value="">{t("copilot.actions.unchanged")}</option>
          {PRIORITIES.map((value) => (
            <option key={value} value={value}>
              {value}
            </option>
          ))}
        </select>
      </label>
      <label className="flex items-center gap-1 text-caption-sm-regular text-tertiary">
        {t("copilot.actions.state")}
        <select
          value={stateId}
          onChange={(event) => setStateId(event.target.value)}
          className="grow rounded-sm border border-subtle bg-layer-2 px-1 py-1 text-caption-sm-regular text-primary"
        >
          <option value="">{t("copilot.actions.unchanged")}</option>
          {(states ?? []).map((state) => (
            <option key={state.id} value={state.id}>
              {state.name}
            </option>
          ))}
        </select>
      </label>
      <label className="flex items-center gap-1 text-caption-sm-regular text-tertiary">
        {t("copilot.actions.start_date")}
        <input
          type="date"
          value={startDate}
          aria-label={t("copilot.actions.start_date")}
          onChange={(event) => setStartDate(event.target.value)}
          className="grow rounded-sm border border-subtle bg-layer-2 px-1 py-1 text-caption-sm-regular text-primary"
        />
      </label>
      <label className="flex items-center gap-1 text-caption-sm-regular text-tertiary">
        {t("copilot.actions.target_date")}
        <input
          type="date"
          value={targetDate}
          aria-label={t("copilot.actions.target_date")}
          onChange={(event) => setTargetDate(event.target.value)}
          className="grow rounded-sm border border-subtle bg-layer-2 px-1 py-1 text-caption-sm-regular text-primary"
        />
      </label>
    </div>
  );
});

/**
 * `archive_work_items` / `delete_work_items` — one red card naming every work
 * item the proposal will archive or delete. The resolved identifiers arrive in
 * the description (a scope) or in `identifiers` (explicit), so the card shows
 * the count and names, plus the explicit list when the model spelled them out.
 */
const BulkDestroyWorkItemsCard = observer(function BulkDestroyWorkItemsCard(props: {
  workspaceSlug: string;
  action: Action;
  onApprove: (workspaceSlug: string, actionId: string, argumentsOverride?: Record<string, unknown>) => void;
  onReject: RejectHandler;
  disabled?: boolean;
}) {
  const { workspaceSlug, action, onApprove, onReject, disabled } = props;
  const { t } = useTranslation();
  const isDelete = action.tool === "delete_work_items";
  const identifiers = Array.isArray(action.arguments.identifiers)
    ? action.arguments.identifiers.filter((value): value is string => typeof value === "string")
    : [];
  return (
    <div className="w-full rounded-md border border-danger-strong bg-danger-subtle/50 p-3">
      <p className="mb-1 flex items-center gap-1.5 text-caption-md-medium text-danger-primary">
        <span aria-hidden>⚠</span>{" "}
        {isDelete ? t("copilot.actions.this_cannot_be_undone") : t("copilot.actions.these_items_leave_views")}
      </p>
      <p className="text-body-sm-medium text-primary">{action.description}</p>
      {identifiers.length > 0 && (
        <ul className="mt-2 flex max-h-40 flex-col gap-1 overflow-auto rounded-sm bg-layer-2 p-2">
          {identifiers.map((identifier) => (
            <li key={identifier} className="text-caption-sm-regular text-secondary">
              {identifier}
            </li>
          ))}
        </ul>
      )}
      <div className="mt-2 flex items-center gap-2">
        <Button
          variant="danger"
          size="md"
          stretch="auto"
          label={t("copilot.actions.approve_anyway")}
          disabled={disabled}
          onClick={() => void onApprove(workspaceSlug, action.id)}
        />
        <RejectControl disabled={disabled} onReject={(note) => onReject(workspaceSlug, action.id, note)} />
      </div>
      <div className="mt-1">
        <Countdown proposedAt={action.proposed_at} />
      </div>
    </div>
  );
});

/**
 * `create_work_items` — one card: the origin note, the shared editable form,
 * and a single Approve that sends the form's edits along (no second "shall I go
 * ahead?" is asked). The same `CreateWorkItemsForm` is embedded in each batch row.
 */
const CreateWorkItemsCard = observer(function CreateWorkItemsCard(props: {
  workspaceSlug: string;
  action: Action;
  onApprove: (workspaceSlug: string, actionId: string, argumentsOverride?: Record<string, unknown>) => void;
  onReject: RejectHandler;
  disabled?: boolean;
}) {
  const { workspaceSlug, action, onApprove, onReject, disabled } = props;
  const { t } = useTranslation();
  const source = typeof action.arguments.source_identifier === "string" ? action.arguments.source_identifier : "";
  const documentOrigin =
    typeof action.arguments.vault_path === "string"
      ? action.arguments.vault_path
      : typeof action.arguments.document_id === "string"
        ? action.arguments.document_id
        : "";
  const attachmentOrigin = typeof action.arguments.attachment_id === "string" ? action.arguments.attachment_id : "";
  const [override, setOverride] = useState<Record<string, unknown>>(() => ({ ...action.arguments }));
  const [valid, setValid] = useState<boolean>(() => itemDrafts(action).some((draft) => draft.include));

  return (
    <div className="w-full rounded-md border border-subtle p-3">
      <p className="text-body-sm-medium text-primary">{action.description}</p>

      {documentOrigin && !source && (
        <p className="mt-1 text-caption-sm-regular text-tertiary">
          {t("copilot.actions.from", { source: documentOrigin })}
        </p>
      )}

      {attachmentOrigin && !source && !documentOrigin && (
        <p className="mt-1 text-caption-sm-regular text-tertiary">{t("copilot.actions.file_attached_to_each_item")}</p>
      )}

      <CreateWorkItemsForm
        workspaceSlug={workspaceSlug}
        action={action}
        onChange={setOverride}
        onValidityChange={setValid}
      />

      <div className="mt-2 flex items-center gap-2">
        <Button
          variant="primary"
          size="md"
          stretch="auto"
          label={t("copilot.actions.approve_all")}
          disabled={!valid || disabled}
          onClick={() => void onApprove(workspaceSlug, action.id, override)}
        />
        <RejectControl disabled={disabled} onReject={(note) => onReject(workspaceSlug, action.id, note)} />
      </div>
      <div className="mt-1">
        <Countdown proposedAt={action.proposed_at} />
      </div>
    </div>
  );
});

/**
 * `create_modules` — one card: the shared editable form plus a single Approve
 * that sends its edits along (no second "shall I go ahead?" is asked). The same
 * `CreateModulesForm` is embedded in each batch row.
 */
const CreateModulesCard = observer(function CreateModulesCard(props: {
  workspaceSlug: string;
  action: Action;
  onApprove: (workspaceSlug: string, actionId: string, argumentsOverride?: Record<string, unknown>) => void;
  onReject: RejectHandler;
  disabled?: boolean;
}) {
  const { workspaceSlug, action, onApprove, onReject, disabled } = props;
  const { t } = useTranslation();
  const [override, setOverride] = useState<Record<string, unknown>>(() => ({ ...action.arguments }));
  const [valid, setValid] = useState<boolean>(() => moduleDrafts(action).some((draft) => draft.include));

  return (
    <div className="w-full rounded-md border border-subtle p-3">
      <p className="text-body-sm-medium text-primary">{action.description}</p>

      <CreateModulesForm
        workspaceSlug={workspaceSlug}
        action={action}
        onChange={setOverride}
        onValidityChange={setValid}
      />

      <div className="mt-2 flex items-center gap-2">
        <Button
          variant="primary"
          size="md"
          stretch="auto"
          label={t("copilot.actions.approve_all")}
          disabled={!valid || disabled}
          onClick={() => void onApprove(workspaceSlug, action.id, override)}
        />
        <RejectControl disabled={disabled} onReject={(note) => onReject(workspaceSlug, action.id, note)} />
      </div>
      <div className="mt-1">
        <Countdown proposedAt={action.proposed_at} />
      </div>
    </div>
  );
});

/**
 * `move_work_items` — one card naming the source and target modules, with the
 * target editable before approval. The description already carries the resolved
 * count and module names; the form lets the user redirect the move without
 * re-asking the model. The same `MoveWorkItemsForm` is embedded in each batch row.
 */
const MoveWorkItemsCard = observer(function MoveWorkItemsCard(props: {
  workspaceSlug: string;
  action: Action;
  onApprove: (workspaceSlug: string, actionId: string, argumentsOverride?: Record<string, unknown>) => void;
  onReject: RejectHandler;
  disabled?: boolean;
}) {
  const { workspaceSlug, action, onApprove, onReject, disabled } = props;
  const { t } = useTranslation();
  const sourceModuleId = typeof action.arguments.source_module_id === "string" ? action.arguments.source_module_id : "";
  const [override, setOverride] = useState<Record<string, unknown>>(() => ({ ...action.arguments }));
  const [valid, setValid] = useState<boolean>(() =>
    typeof action.arguments.target_module_id === "string" && action.arguments.target_module_id.length > 0
      ? action.arguments.target_module_id !== sourceModuleId
      : false
  );

  return (
    <div className="w-full rounded-md border border-subtle p-3">
      <p className="text-body-sm-medium text-primary">{action.description}</p>
      <MoveWorkItemsForm
        workspaceSlug={workspaceSlug}
        action={action}
        onChange={setOverride}
        onValidityChange={setValid}
      />
      <div className="mt-2 flex items-center gap-2">
        <Button
          variant="primary"
          size="md"
          stretch="auto"
          label={t("copilot.actions.approve")}
          disabled={!valid || disabled}
          onClick={() => void onApprove(workspaceSlug, action.id, override)}
        />
        <RejectControl disabled={disabled} onReject={(note) => onReject(workspaceSlug, action.id, note)} />
      </div>
      <div className="mt-1">
        <Countdown proposedAt={action.proposed_at} />
      </div>
    </div>
  );
});

/**
 * `update_work_items` — one card showing the single change applied to every
 * matching work item, with the fields editable before approval. The description
 * already carries the resolved count and identifiers; the form lets the user
 * adjust the change without re-asking the model. The same `UpdateWorkItemsForm`
 * is embedded in each batch row.
 */
const UpdateWorkItemsCard = observer(function UpdateWorkItemsCard(props: {
  workspaceSlug: string;
  action: Action;
  onApprove: (workspaceSlug: string, actionId: string, argumentsOverride?: Record<string, unknown>) => void;
  onReject: RejectHandler;
  disabled?: boolean;
}) {
  const { workspaceSlug, action, onApprove, onReject, disabled } = props;
  const { t } = useTranslation();
  const { alwaysShowDiffs } = useCopilot();
  const [override, setOverride] = useState<Record<string, unknown>>(() => ({ ...action.arguments }));

  return (
    <div className="w-full rounded-md border border-subtle p-3">
      <p className="text-body-sm-medium text-primary">{action.description}</p>
      {action.preview_diff && alwaysShowDiffs && <PreviewDiff diff={action.preview_diff} />}
      <UpdateWorkItemsForm workspaceSlug={workspaceSlug} action={action} onChange={setOverride} />
      <div className="mt-2 flex items-center gap-2">
        <Button
          variant="primary"
          size="md"
          stretch="auto"
          label={t("copilot.actions.approve")}
          disabled={disabled}
          onClick={() => void onApprove(workspaceSlug, action.id, override)}
        />
        <RejectControl disabled={disabled} onReject={(note) => onReject(workspaceSlug, action.id, note)} />
      </div>
      <div className="mt-1">
        <Countdown proposedAt={action.proposed_at} />
      </div>
    </div>
  );
});

/** Which tools have a rich single-pending edit form to reuse inside a batch row. */
const EDITABLE_FORM_TOOLS = new Set(["create_work_items", "create_modules", "move_work_items", "update_work_items"]);

/**
 * One pending write inside the batch: a checkbox that selects it for approval,
 * its description, and — for the tools that have a rich single card — that same
 * edit form in an expandable row. The form stays mounted while collapsed so
 * edits survive a collapse; it reports its final arguments through `onChange`.
 */
const BatchPendingActionRow = observer(function BatchPendingActionRow(props: {
  workspaceSlug: string;
  action: Action;
  selected: boolean;
  onToggle: (value: boolean) => void;
  onChange: (override: Record<string, unknown>) => void;
}) {
  const { workspaceSlug, action, selected, onToggle, onChange } = props;
  const { t } = useTranslation();
  const { editForms, setEditFormExpanded } = useCopilot();
  const editable = EDITABLE_FORM_TOOLS.has(action.tool);
  // The open/closed state lives in low-level state, seeded from the store and
  // written back on every toggle, so it survives the batch list re-rendering
  // (a card added/removed never collapses a form the user already opened).
  const [expanded, setExpanded] = useState<boolean>(() => editForms[action.id]?.expanded ?? false);

  const toggleExpanded = () => {
    const next = !expanded;
    setExpanded(next);
    setEditFormExpanded(action.id, next);
  };

  return (
    <li className={cn("rounded-sm border border-subtle p-2", !selected && "opacity-50")}>
      <div className="flex items-start gap-2">
        <label className="flex min-w-0 grow items-start gap-2">
          <input
            type="checkbox"
            checked={selected}
            aria-label={t("copilot.actions.include_this_change")}
            onChange={(event) => onToggle(event.target.checked)}
            className="mt-0.5"
          />
          <span className="text-body-sm-regular text-primary">{action.description}</span>
        </label>
        {editable && (
          <button
            type="button"
            onClick={toggleExpanded}
            aria-expanded={expanded}
            className="shrink-0 rounded-sm border border-subtle px-2 py-0.5 text-caption-sm-medium text-tertiary hover:text-primary"
          >
            {expanded ? t("copilot.actions.hide") : t("copilot.actions.edit")}
          </button>
        )}
      </div>
      {editable ? (
        <div hidden={!expanded} className="mt-2 pl-5">
          {action.tool === "create_work_items" ? (
            <CreateWorkItemsForm workspaceSlug={workspaceSlug} action={action} onChange={onChange} />
          ) : action.tool === "create_modules" ? (
            <CreateModulesForm workspaceSlug={workspaceSlug} action={action} onChange={onChange} />
          ) : action.tool === "move_work_items" ? (
            <MoveWorkItemsForm workspaceSlug={workspaceSlug} action={action} onChange={onChange} />
          ) : (
            <UpdateWorkItemsForm workspaceSlug={workspaceSlug} action={action} onChange={onChange} />
          )}
        </div>
      ) : (
        <div className="mt-1">
          <ActionDetails action={action} />
        </div>
      )}
    </li>
  );
});

/**
 * Several writes proposed together: one card, a checkbox per write, and — for
 * the tools with a rich single card — each write's own edit form inside an
 * expandable row. "Approve selected" sends every checked card's edited arguments
 * (read from the ref the forms write into); unchecked cards are skipped, so the
 * store settles once and sends a single resume request.
 */
function BatchActionsCard(props: {
  workspaceSlug: string;
  actions: Action[];
  onApprove: (workspaceSlug: string, actionId: string, argumentsOverride?: Record<string, unknown>) => void;
  onReject: RejectHandler;
  onSkip: (workspaceSlug: string, actionId: string) => void;
  disabled?: boolean;
}) {
  const { workspaceSlug, actions, onApprove, onReject, onSkip, disabled } = props;
  const { t } = useTranslation();
  const [selected, setSelected] = useState<Record<string, boolean>>(() =>
    Object.fromEntries(actions.map((action) => [action.id, true]))
  );
  // The latest edited arguments per card, keyed by action id. Each form writes
  // into this as the user types; nothing re-renders on a keystroke.
  const overrides = useRef<Record<string, Record<string, unknown>>>({});

  const toggle = (id: string, value: boolean) => setSelected((previous) => ({ ...previous, [id]: value }));

  const approveSelected = () => {
    // One decision for the whole set: checked cards are approved with their
    // edited arguments, unchecked are skipped — the store settles once and
    // sends a single resume request.
    actions.forEach((action) => {
      if (selected[action.id] === false) void onSkip(workspaceSlug, action.id);
      else void onApprove(workspaceSlug, action.id, overrides.current[action.id]);
    });
  };

  const rejectSelected = (note?: string) => {
    actions.forEach((action) => {
      if (selected[action.id] === false) onSkip(workspaceSlug, action.id);
      else onReject(workspaceSlug, action.id, note);
    });
  };

  return (
    <div className="w-full rounded-md border border-subtle p-3">
      <p className="text-body-sm-medium text-primary">
        {t("copilot.actions.propose_changes", { count: actions.length })}
      </p>
      <ul className="mt-2 flex flex-col gap-2">
        {actions.map((action) => (
          <BatchPendingActionRow
            key={action.id}
            workspaceSlug={workspaceSlug}
            action={action}
            selected={selected[action.id] !== false}
            onToggle={(value) => toggle(action.id, value)}
            onChange={(override) => {
              overrides.current[action.id] = override;
            }}
          />
        ))}
      </ul>
      <div className="mt-2 flex items-center gap-2">
        <Button
          variant="primary"
          size="md"
          stretch="auto"
          label={t("copilot.actions.approve_selected")}
          disabled={disabled || !actions.some((action) => selected[action.id] !== false)}
          onClick={approveSelected}
        />
        <RejectControl disabled={disabled} onReject={rejectSelected} />
      </div>
      <div className="mt-1">
        <Countdown proposedAt={actions[0]?.proposed_at} />
      </div>
    </div>
  );
}
