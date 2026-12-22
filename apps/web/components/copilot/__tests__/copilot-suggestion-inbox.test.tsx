/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { TAICopilotSuggestion, TAICopilotSuggestionInbox } from "@plane/types";
import { CopilotSuggestionInbox } from "../copilot-suggestion-inbox";

vi.mock("@plane/i18n", async () => await import("./test-i18n").then((module) => module.default));

// The inbox only touches the store's badge setter; a plain object stands in.
const store = vi.hoisted(() => ({ setSuggestionCount: vi.fn() }));
vi.mock("@/hooks/store/use-copilot", () => ({ useCopilot: () => store }));

const service = vi.hoisted(() => ({
  decideCopilotSuggestion: vi.fn(),
  resumeCopilotTurn: vi.fn(),
}));
vi.mock("@plane/services", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@plane/services")>();
  return {
    ...actual,
    AICopilotService: class {
      decideCopilotSuggestion = service.decideCopilotSuggestion;
      resumeCopilotTurn = service.resumeCopilotTurn;
    },
  };
});

const toast = vi.hoisted(() => vi.fn());
vi.mock("@plane/blocks/toast", () => ({ setToast: toast }));

const suggestion = (overrides: Partial<TAICopilotSuggestion> = {}): TAICopilotSuggestion => ({
  id: "sug-1",
  tool: "update_work_item",
  arguments: {},
  edited_arguments: null,
  editable_fields: [],
  status: "pending",
  description: "Move PR-1 Billing breaks to In progress",
  rule: { id: "rule-1", name: "Tidy up intake", kind: "workspace", enabled: true },
  trigger: {
    type: "event",
    summary: "work_item.created PR-1 Billing breaks",
    events: [],
    run_id: "run-1",
    run_status: "done",
    ran_at: new Date().toISOString(),
  },
  author: null,
  preview_diff: {
    tool: "update_work_item",
    count: 1,
    items: [{ identifier: "PR-1", fields: [{ field: "State", before: "Todo", after: "In progress" }] }],
  },
  affected_count: 1,
  plan_id: null,
  created_at: new Date().toISOString(),
  expires_at: new Date(Date.now() + 3_600_000).toISOString(),
  decided_at: null,
  snoozed_until: null,
  can_decide: true,
  ...overrides,
});

const inbox = (overrides: Partial<TAICopilotSuggestionInbox> = {}): TAICopilotSuggestionInbox => ({
  suggestions: [suggestion()],
  total: 1,
  page: 1,
  page_size: 20,
  has_more: false,
  permissions: { can_approve: true, approval_policy: "admins_only", is_admin: true },
  count: { total: 1, actionable: 1, can_approve: true },
  ...overrides,
});

const renderInbox = (data: TAICopilotSuggestionInbox = inbox(), props: { canApprove?: boolean } = {}) => {
  const refresh = vi.fn();
  const payload =
    props.canApprove !== undefined
      ? { ...data, permissions: { ...data.permissions, can_approve: props.canApprove } }
      : data;
  render(
    <CopilotSuggestionInbox
      workspaceSlug="acme"
      data={payload}
      isLoading={false}
      error={null}
      refresh={refresh}
      onBackToChat={vi.fn()}
      onResume={vi.fn()}
    />
  );
  return { refresh };
};

describe("CopilotSuggestionInbox", () => {
  beforeEach(() => {
    // Each test renders its own inbox; a leftover tree from the last one would
    // make a shared test id ambiguous.
    cleanup();
    service.decideCopilotSuggestion.mockReset();
    service.resumeCopilotTurn.mockReset();
    store.setSuggestionCount.mockReset();
    toast.mockReset();
  });

  it("shows each suggestion with its agent, why it fired and its diff", () => {
    renderInbox();

    expect(screen.getByTestId("suggestion-description").textContent).toBe("Move PR-1 Billing breaks to In progress");
    expect(screen.getByTestId("suggestion-rule").textContent).toContain("Tidy up intake");
    expect(screen.getByTestId("suggestion-trigger").textContent).toContain("work_item.created PR-1 Billing breaks");
    const diff = screen.getByTestId("suggestion-diff");
    expect(diff.textContent).toContain("Todo");
    expect(diff.textContent).toContain("In progress");
  });

  it("keeps the launcher badge in step with the server count", () => {
    renderInbox(inbox({ count: { total: 3, actionable: 3, can_approve: true } }));

    expect(store.setSuggestionCount).toHaveBeenCalledWith(3);
  });

  it("offers Approve to a caller the approval policy allows", () => {
    renderInbox();

    expect(screen.getByTestId("suggestion-approve")).toBeTruthy();
    expect(screen.queryByTestId("suggestion-waiting")).toBeNull();
  });

  it("shows 'waiting for an admin' instead of Approve to a member under admins-only", () => {
    renderInbox(inbox(), { canApprove: false });

    expect(screen.queryByTestId("suggestion-approve")).toBeNull();
    expect(screen.queryByTestId("suggestion-reject")).toBeNull();
    expect(screen.getByTestId("suggestion-waiting").textContent).toContain("Waiting for an admin");
  });

  it("applies collected approve rulings through the shared resume path, once", async () => {
    const user = userEvent.setup();
    service.resumeCopilotTurn.mockResolvedValue(undefined);
    const { refresh } = renderInbox();

    await user.click(screen.getByTestId("suggestion-approve"));
    await user.click(screen.getByTestId("suggestions-apply"));

    await waitFor(() => expect(service.resumeCopilotTurn).toHaveBeenCalledTimes(1));
    const [, body] = service.resumeCopilotTurn.mock.calls[0];
    expect(body.decision.outcomes).toEqual([{ id: "sug-1", approved: true }]);
    expect(refresh).toHaveBeenCalled();
  });

  it("rejects straight away through the decide endpoint, without executing", async () => {
    const user = userEvent.setup();
    service.decideCopilotSuggestion.mockResolvedValue({ suggestion: suggestion({ status: "rejected" }) });
    const { refresh } = renderInbox();

    await user.click(screen.getByTestId("suggestion-reject"));
    await user.type(await screen.findByTestId("suggestion-reject-note"), "Not now");
    await user.click(screen.getByTestId("suggestion-confirm-reject"));

    await waitFor(() =>
      expect(service.decideCopilotSuggestion).toHaveBeenCalledWith("acme", "sug-1", {
        action: "reject",
        note: "Not now",
      })
    );
    expect(service.resumeCopilotTurn).not.toHaveBeenCalled();
    expect(refresh).toHaveBeenCalled();
  });

  it("snoozes a row immediately for this caller", async () => {
    const user = userEvent.setup();
    service.decideCopilotSuggestion.mockResolvedValue({ suggestion: suggestion() });
    renderInbox(inbox(), { canApprove: false });

    await user.click(screen.getByTestId("suggestion-snooze"));

    await waitFor(() =>
      expect(service.decideCopilotSuggestion).toHaveBeenCalledWith("acme", "sug-1", { action: "snooze", minutes: 60 })
    );
  });

  it("pauses the agent that produced the suggestion", async () => {
    const user = userEvent.setup();
    service.decideCopilotSuggestion.mockResolvedValue({ suggestion: suggestion(), rule_paused: true });
    renderInbox();

    await user.click(screen.getByTestId("suggestion-pause-rule"));

    await waitFor(() =>
      expect(service.decideCopilotSuggestion).toHaveBeenCalledWith("acme", "sug-1", { action: "pause_rule" })
    );
  });

  it("lists decided suggestions under the Decided tab", async () => {
    const user = userEvent.setup();
    renderInbox(inbox({ suggestions: [suggestion({ status: "applied" })] }));

    // The open tab is empty because the only row is decided.
    expect(screen.getByTestId("suggestions-empty")).toBeTruthy();
    await user.click(screen.getByTestId("suggestions-tab-done"));
    expect(screen.getByTestId("suggestion-card").getAttribute("data-status")).toBe("applied");
  });

  it("shows an empty state when nothing is waiting", () => {
    renderInbox(inbox({ suggestions: [], total: 0 }));

    expect(screen.getByTestId("suggestions-empty").textContent).toContain("No suggestions yet");
  });

  it("surfaces a load error", () => {
    render(
      <CopilotSuggestionInbox
        workspaceSlug="acme"
        isLoading={false}
        error="Could not load"
        refresh={vi.fn()}
        onBackToChat={vi.fn()}
        onResume={vi.fn()}
      />
    );

    expect(screen.getByTestId("suggestions-error").textContent).toBe("Could not load");
  });
});
