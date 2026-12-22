/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { TCopilotAgentRule, TCopilotAgentRunNow } from "@plane/types";
import { AgentRuleCard } from "../agent-rule-card";

vi.mock(
  "@plane/i18n",
  async () => await import("../../../copilot/__tests__/test-i18n").then((module) => module.default)
);

const rule = (overrides: Partial<TCopilotAgentRule> = {}): TCopilotAgentRule => ({
  id: "rule-1",
  workspace: "ws-1",
  project: { id: "p-1", name: "Launch", identifier: "LAU" },
  owner: { id: "u-1", display_name: "Ada", email: "ada@example.com" },
  kind: "personal",
  builtin_key: "",
  name: "Tidy up intake",
  instruction: "Triage new requests every morning.",
  trigger_type: "schedule",
  trigger_config: { cron: "0 9 * * *", timezone: "UTC" },
  allowed_tools: ["update_work_item"],
  enabled: true,
  paused_reason: "",
  paused_code: "",
  daily_token_budget: null,
  max_runs_per_hour: 20,
  delivery: "inbox",
  next_run_at: "2026-12-23T09:00:00Z",
  can_run: true,
  run_blocked_reason: "",
  last_run: null,
  trigger_summary: "Every day at 09:00 (UTC)",
  provider: "OpenAI · gpt-4o-mini",
  tokens_today: 1200,
  created_at: "2026-12-20T09:00:00Z",
  updated_at: "2026-12-20T09:00:00Z",
  ...overrides,
});

const runNow = (overrides: Partial<TCopilotAgentRunNow> = {}): TCopilotAgentRunNow => ({
  status: "done",
  report: "Two requests need a priority.",
  suggestions: [
    {
      id: "s-1",
      tool: "update_work_item",
      arguments: {},
      edited_arguments: null,
      editable_fields: [],
      status: "pending",
      description: "Set LAU-12 to high priority",
      rule: { id: "rule-1", name: "Tidy up intake", kind: "personal", enabled: true },
      trigger: null,
      author: null,
      preview_diff: null,
      affected_count: 1,
      plan_id: null,
      created_at: "2026-12-22T09:00:00Z",
      expires_at: "2026-12-23T09:00:00Z",
      decided_at: null,
      snoozed_until: null,
      can_decide: false,
    },
  ],
  blocked_reason: "",
  run: null,
  rule: rule(),
  ...overrides,
});

const setup = (overrides: Partial<TCopilotAgentRule> = {}, canEdit = true) => {
  const onPause = vi.fn().mockResolvedValue(undefined);
  const onEdit = vi.fn();
  const onDelete = vi.fn().mockResolvedValue(undefined);
  const onRunNow = vi.fn().mockResolvedValue(runNow());
  render(
    <AgentRuleCard
      rule={rule(overrides)}
      canEdit={canEdit}
      onPause={onPause}
      onEdit={onEdit}
      onDelete={onDelete}
      onRunNow={onRunNow}
    />
  );
  return { onPause, onEdit, onDelete, onRunNow };
};

describe("AgentRuleCard", () => {
  beforeEach(() => {
    cleanup();
  });

  it("shows what runs it, what it does, the owner and the provider that pays", () => {
    setup();

    expect(screen.getByTestId("agent-rule-name").textContent).toBe("Tidy up intake");
    expect(screen.getByTestId("agent-rule-trigger").textContent).toContain("Every day at 09:00 (UTC)");
    expect(screen.getByTestId("agent-rule-trigger").textContent).toContain("LAU");
    expect(screen.getByTestId("agent-rule-instruction").textContent).toBe("Triage new requests every morning.");
    expect(screen.getByTestId("agent-rule-owner").textContent).toContain("Ada");
    expect(screen.getByTestId("agent-rule-provider").textContent).toBe("OpenAI · gpt-4o-mini");
    expect(screen.getByTestId("agent-rule-tokens-today").textContent).toContain("1200");
  });

  it("says it has not run yet before its first run", () => {
    setup();

    expect(screen.getByTestId("agent-rule-last-run").textContent).toBe("Has not run yet");
  });

  it("shows the stale threshold its owner chose", () => {
    setup({
      builtin_key: "stale_work",
      name: "Stale work",
      instruction: "The work items ... have not moved in 3 days.",
      preferences: { stale_days: 3 },
    });

    expect(screen.getByTestId("agent-rule-stale-days").textContent).toBe("3 days without an update");
  });

  it("shows no stale row for a rule without that preference", () => {
    setup();

    expect(screen.queryByTestId("agent-rule-stale-days")).toBeNull();
  });

  it("shows the last run's time, tokens and suggestions", () => {
    setup({
      last_run: {
        id: "run-1",
        rule_id: "rule-1",
        rule_name: "Tidy up intake",
        trigger_summary: "schedule",
        status: "done",
        prompt_tokens: 900,
        completion_tokens: 100,
        cached_tokens: 0,
        proposals_created: 2,
        trace_id: "",
        error: "",
        started_at: "2026-12-22T09:00:00Z",
        finished_at: "2026-12-22T09:01:00Z",
        created_at: "2026-12-22T09:00:00Z",
      },
    });

    const lastRun = screen.getByTestId("agent-rule-last-run").textContent ?? "";
    expect(lastRun).toContain("1000");
    expect(lastRun).toContain("2 suggestions");
  });

  it("explains why a paused rule is paused, in the server's words", () => {
    setup({
      enabled: false,
      paused_code: "no_provider",
      paused_reason: "Connect a personal AI provider to run this agent.",
    });

    expect(screen.getByTestId("agent-rule-paused-reason").textContent).toContain("Connect a personal AI provider");
    expect(screen.getByTestId("agent-rule-card").getAttribute("data-paused")).toBe("true");
  });

  it("pauses a running rule and resumes a paused one", async () => {
    const user = userEvent.setup();
    const { onPause } = setup();

    await user.click(screen.getByRole("button", { name: "Pause" }));
    await waitFor(() => expect(onPause).toHaveBeenCalledWith(expect.objectContaining({ id: "rule-1" }), true));

    cleanup();
    const resumed = setup({ enabled: false, paused_reason: "Paused by hand." });
    await user.click(screen.getByRole("button", { name: "Resume" }));
    await waitFor(() => expect(resumed.onPause).toHaveBeenCalledWith(expect.objectContaining({ id: "rule-1" }), false));
  });

  it("previews what it would suggest without saving anything", async () => {
    const user = userEvent.setup();
    const { onRunNow } = setup();

    await user.click(screen.getByRole("button", { name: "Run now" }));

    await waitFor(() => expect(onRunNow).toHaveBeenCalledWith(expect.objectContaining({ id: "rule-1" })));
    const preview = screen.getByTestId("agent-rule-preview");
    expect(preview.textContent).toContain("Set LAU-12 to high priority");
    expect(preview.textContent).toContain("This was only a test");
  });

  it("reports a blocked run in the preview instead of pretending it worked", async () => {
    const user = userEvent.setup();
    setup();
    const onRunNow = vi
      .fn()
      .mockResolvedValue(
        runNow({ suggestions: [], report: "", blocked_reason: "Proactive agents are switched off for this workspace." })
      );
    cleanup();
    render(
      <AgentRuleCard rule={rule()} canEdit onPause={vi.fn()} onEdit={vi.fn()} onDelete={vi.fn()} onRunNow={onRunNow} />
    );

    await user.click(screen.getByRole("button", { name: "Run now" }));

    await waitFor(() => expect(screen.getByTestId("agent-rule-preview").textContent).toContain("switched off"));
    expect(screen.getByTestId("agent-rule-preview").textContent).toContain("Nothing to suggest right now.");
  });

  it("shows a plain error when the test run cannot start", async () => {
    const user = userEvent.setup();
    const onRunNow = vi.fn().mockRejectedValue({ error: "Connect a personal AI provider to run this agent." });
    render(
      <AgentRuleCard rule={rule()} canEdit onPause={vi.fn()} onEdit={vi.fn()} onDelete={vi.fn()} onRunNow={onRunNow} />
    );

    await user.click(screen.getByRole("button", { name: "Run now" }));

    await waitFor(() =>
      expect(screen.getByTestId("agent-rule-run-error").textContent).toBe(
        "Connect a personal AI provider to run this agent."
      )
    );
  });

  it("hides the controls from someone who may not edit the rule", () => {
    setup({}, false);

    expect(screen.queryByRole("button", { name: "Pause" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Delete" })).toBeNull();
    // The card is still readable.
    expect(screen.getByTestId("agent-rule-name").textContent).toBe("Tidy up intake");
  });
});
