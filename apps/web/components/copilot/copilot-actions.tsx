/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
import { useEffect, useState } from "react";
// plane imports
import { Button } from "@makeplane/propel/components/button";
import { cn } from "@plane/utils";
import type { TAICopilotCardStatus } from "@plane/types";
// hooks
import { useCopilot } from "@/hooks/store/use-copilot";
import { useProjectState } from "@/hooks/store/use-project-state";
import type { TCopilotTurn } from "@/store/copilot.store";
import { CARD_EXPIRY_MS } from "@/store/copilot.store";
import { CopilotActionResultView } from "./copilot-result";

type Action = TCopilotTurn["actions"][number];

const DESTRUCTIVE_ACTIONS = new Set([
  "delete_work_item",
  "archive_work_item",
  "vault_delete",
  "archive_module",
  "delete_module",
  "delete_view",
  "restore_page_version",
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
]);
const PRIORITIES = ["none", "low", "medium", "high", "urgent"] as const;

/** One proposed work item in a `create_work_items` batch, as edited on the card. */
type WorkItemDraft = {
  id: string;
  name: string;
  priority: string;
  state_id: string;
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
        priority: typeof record.priority === "string" ? record.priority : "none",
        state_id: typeof record.state_id === "string" ? record.state_id : "",
        include: true,
      };
    })
    .filter((draft) => draft.name.trim().length > 0);
}

function actionStatusText(action: Action): string {
  if (action.status === "approved") return "Approved and applied.";
  if (action.status === "rejected") return "Rejected.";
  if (action.status === "expired") return "Expired — unanswered.";
  if (action.status === "skipped") return "Skipped.";
  if (action.status === "failed") return action.error ?? "Could not apply. Check permissions or try again.";
  return "";
}

const STATUS_LABEL: Record<TAICopilotCardStatus, string> = {
  waiting: "Waiting",
  pending: "Waiting",
  approved: "Approved",
  rejected: "Rejected",
  failed: "Failed",
  expired: "Expired",
  skipped: "Skipped",
};

/** Remaining time until a pending card expires, or null when already past. */
function remainingMs(proposedAt: string | undefined, now: number): number | null {
  if (!proposedAt) return null;
  const parsed = Date.parse(proposedAt);
  if (Number.isNaN(parsed)) return null;
  return parsed + CARD_EXPIRY_MS - now;
}

/** "23h 59m" style countdown, ticking once a second while the card is pending. */
function Countdown(props: { proposedAt?: string }) {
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
  return <span className="text-caption-sm-regular text-tertiary">Expires in {label}</span>;
}

export const CopilotActions = observer(function CopilotActions(props: { workspaceSlug: string; actions: Action[] }) {
  const { workspaceSlug, actions } = props;
  const { approve, reject, skip, repropose } = useCopilot();

  const pending = actions.filter((action) => action.status === "waiting" || action.status === "pending");
  const settled = actions.filter((action) => action.status !== "waiting" && action.status !== "pending");

  return (
    <div className="flex flex-col gap-2">
      {settled.map((action) => (
        <SettledActionCard key={action.id} workspaceSlug={workspaceSlug} action={action} onRepropose={repropose} />
      ))}

      {pending.length === 1 &&
        (pending[0].tool === "create_work_items" ? (
          <CreateWorkItemsCard
            workspaceSlug={workspaceSlug}
            action={pending[0]}
            onApprove={approve}
            onReject={reject}
          />
        ) : (
          <SimpleActionCard workspaceSlug={workspaceSlug} action={pending[0]} onApprove={approve} onReject={reject} />
        ))}

      {pending.length > 1 && (
        <BatchActionsCard
          workspaceSlug={workspaceSlug}
          actions={pending}
          onApprove={approve}
          onReject={reject}
          onSkip={skip}
        />
      )}
    </div>
  );
});

function SettledActionCard(props: {
  workspaceSlug: string;
  action: Action;
  onRepropose: (workspaceSlug: string, actionId: string) => void;
}) {
  const { workspaceSlug, action, onRepropose } = props;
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
          {STATUS_LABEL[action.status]}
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
            {actionStatusText(action)}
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
            label="Re-propose"
            onClick={() => void onRepropose(workspaceSlug, action.id)}
          />
        </div>
      )}
    </div>
  );
}

type RejectHandler = (workspaceSlug: string, actionId: string, note?: string) => void;

/** Approve/Reject controls shared by the pending cards, with an optional note on reject. */
function RejectControl(props: { onReject: (note?: string) => void }) {
  const [askingNote, setAskingNote] = useState(false);
  const [note, setNote] = useState("");
  if (!askingNote) {
    return <Button variant="secondary" size="md" stretch="auto" label="Reject" onClick={() => setAskingNote(true)} />;
  }
  return (
    <div className="flex grow items-center gap-1">
      <input
        type="text"
        value={note}
        onChange={(event) => setNote(event.target.value)}
        placeholder="Why? (optional)"
        aria-label="Rejection note"
        className="min-w-0 grow rounded-sm border border-subtle bg-layer-2 px-2 py-1 text-caption-sm-regular text-primary outline-none focus:border-accent-strong"
      />
      <Button
        variant="secondary"
        size="md"
        stretch="auto"
        label="Confirm"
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

function SimpleActionCard(props: {
  workspaceSlug: string;
  action: Action;
  onApprove: (workspaceSlug: string, actionId: string, argumentsOverride?: Record<string, unknown>) => void;
  onReject: RejectHandler;
}) {
  const { workspaceSlug, action, onApprove, onReject } = props;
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
          <span aria-hidden>⚠</span> This cannot be undone
        </p>
      )}
      <p className="text-body-sm-medium text-primary">{action.description}</p>
      <ActionDetails action={action} />
      <div className="mt-2 flex items-center gap-2">
        <Button
          variant={destructive ? "danger" : "primary"}
          size="md"
          stretch="auto"
          label={destructive ? "Approve anyway" : "Approve"}
          onClick={() => void onApprove(workspaceSlug, action.id)}
        />
        <RejectControl onReject={(note) => onReject(workspaceSlug, action.id, note)} />
      </div>
      <div className="mt-1">
        <Countdown proposedAt={action.proposed_at} />
      </div>
    </div>
  );
}

function ActionDetails(props: { action: Action }) {
  return (
    <details className="mt-1">
      <summary className="cursor-pointer text-caption-sm-regular text-tertiary">Details</summary>
      <pre className="mt-1 max-h-40 overflow-auto rounded-sm bg-layer-2 p-2 text-caption-sm-regular text-secondary">
        {JSON.stringify(props.action.arguments, null, 2)}
      </pre>
    </details>
  );
}

/**
 * `create_work_items` — one card listing every proposed item, a choice between
 * sub-items and separate items, and editable title/priority/state per item.
 * Approving sends the edits along, so the card is the confirmation: no second
 * "shall I go ahead?" is asked.
 */
const CreateWorkItemsCard = observer(function CreateWorkItemsCard(props: {
  workspaceSlug: string;
  action: Action;
  onApprove: (workspaceSlug: string, actionId: string, argumentsOverride?: Record<string, unknown>) => void;
  onReject: RejectHandler;
}) {
  const { workspaceSlug, action, onApprove, onReject } = props;
  const source = typeof action.arguments.source_identifier === "string" ? action.arguments.source_identifier : "";
  const projectId = typeof action.arguments.project_id === "string" ? action.arguments.project_id : "";
  const { fetchProjectStates, getProjectStates } = useProjectState();
  const states = getProjectStates(projectId || null);
  const [mode, setMode] = useState<"separate" | "sub_items">(
    action.arguments.mode === "sub_items" ? "sub_items" : "separate"
  );
  const [drafts, setDrafts] = useState<WorkItemDraft[]>(() => itemDrafts(action));

  useEffect(() => {
    if (projectId && workspaceSlug) void fetchProjectStates(workspaceSlug, projectId);
  }, [projectId, workspaceSlug, fetchProjectStates]);

  const updateDraft = (id: string, patch: Partial<WorkItemDraft>) =>
    setDrafts((previous) => previous.map((draft) => (draft.id === id ? { ...draft, ...patch } : draft)));

  const approveAll = () => {
    const items = drafts
      .filter((draft) => draft.include && draft.name.trim().length > 0)
      .map((draft) => {
        const item: Record<string, unknown> = { name: draft.name.trim(), priority: draft.priority };
        if (draft.state_id) item.state_id = draft.state_id;
        return item;
      });
    onApprove(workspaceSlug, action.id, { ...action.arguments, mode, items });
  };

  return (
    <div className="w-full rounded-md border border-subtle p-3">
      <p className="text-body-sm-medium text-primary">{action.description}</p>

      <div className="mt-2 flex flex-wrap items-center gap-1 text-caption-sm-regular">
        <span className="text-tertiary">Create as</span>
        <button
          type="button"
          onClick={() => setMode("separate")}
          aria-pressed={mode === "separate"}
          className={cn(
            "rounded-sm border px-2 py-1",
            mode === "separate" ? "border-accent-strong bg-accent-subtle text-primary" : "border-subtle text-tertiary"
          )}
        >
          Separate items
        </button>
        <button
          type="button"
          onClick={() => setMode("sub_items")}
          aria-pressed={mode === "sub_items"}
          className={cn(
            "rounded-sm border px-2 py-1",
            mode === "sub_items" ? "border-accent-strong bg-accent-subtle text-primary" : "border-subtle text-tertiary"
          )}
        >
          {source ? `Sub-items of ${source}` : "Sub-items"}
        </button>
      </div>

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
                aria-label="Title"
                onChange={(event) => updateDraft(draft.id, { name: event.target.value })}
                className="min-w-0 grow rounded-sm border border-subtle bg-layer-2 px-2 py-1 text-body-sm-regular text-primary outline-none focus:border-accent-strong"
              />
            </div>
            <div className="mt-1 grid grid-cols-2 gap-2">
              <label className="flex items-center gap-1 text-caption-sm-regular text-tertiary">
                Priority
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
                State
                <select
                  value={draft.state_id}
                  onChange={(event) => updateDraft(draft.id, { state_id: event.target.value })}
                  className="grow rounded-sm border border-subtle bg-layer-2 px-1 py-1 text-caption-sm-regular text-primary"
                >
                  <option value="">Default</option>
                  {(states ?? []).map((state) => (
                    <option key={state.id} value={state.id}>
                      {state.name}
                    </option>
                  ))}
                </select>
              </label>
            </div>
          </li>
        ))}
      </ul>

      <div className="mt-2 flex items-center gap-2">
        <Button
          variant="primary"
          size="md"
          stretch="auto"
          label="Approve all"
          disabled={!drafts.some((draft) => draft.include && draft.name.trim().length > 0)}
          onClick={approveAll}
        />
        <RejectControl onReject={(note) => onReject(workspaceSlug, action.id, note)} />
      </div>
      <div className="mt-1">
        <Countdown proposedAt={action.proposed_at} />
      </div>
    </div>
  );
});

/** Several writes proposed together: one card, per-item toggles, Approve all. */
function BatchActionsCard(props: {
  workspaceSlug: string;
  actions: Action[];
  onApprove: (workspaceSlug: string, actionId: string, argumentsOverride?: Record<string, unknown>) => void;
  onReject: RejectHandler;
  onSkip: (workspaceSlug: string, actionId: string) => void;
}) {
  const { workspaceSlug, actions, onApprove, onReject, onSkip } = props;
  const [selected, setSelected] = useState<Record<string, boolean>>(() =>
    Object.fromEntries(actions.map((action) => [action.id, true]))
  );

  const toggle = (id: string, value: boolean) => setSelected((previous) => ({ ...previous, [id]: value }));

  const approveAll = () => {
    // One decision for the whole set: checked cards are approved, unchecked are
    // skipped — the store settles once and sends a single resume request.
    actions.forEach((action) => {
      if (selected[action.id] === false) void onSkip(workspaceSlug, action.id);
      else void onApprove(workspaceSlug, action.id);
    });
  };

  const rejectAll = (note?: string) => {
    actions.forEach((action) => {
      if (selected[action.id] === false) onSkip(workspaceSlug, action.id);
      else onReject(workspaceSlug, action.id, note);
    });
  };

  return (
    <div className="w-full rounded-md border border-subtle p-3">
      <p className="text-body-sm-medium text-primary">Propose {actions.length} changes</p>
      <ul className="mt-2 flex flex-col gap-2">
        {actions.map((action) => (
          <li
            key={action.id}
            className={cn("rounded-sm border border-subtle p-2", selected[action.id] === false && "opacity-50")}
          >
            <label className="flex items-start gap-2">
              <input
                type="checkbox"
                checked={selected[action.id] !== false}
                onChange={(event) => toggle(action.id, event.target.checked)}
                className="mt-0.5"
              />
              <span className="text-body-sm-regular text-primary">{action.description}</span>
            </label>
            <ActionDetails action={action} />
          </li>
        ))}
      </ul>
      <div className="mt-2 flex items-center gap-2">
        <Button variant="primary" size="md" stretch="auto" label="Approve all" onClick={approveAll} />
        <RejectControl onReject={rejectAll} />
      </div>
      <div className="mt-1">
        <Countdown proposedAt={actions[0]?.proposed_at} />
      </div>
    </div>
  );
}
