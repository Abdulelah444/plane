/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { SWRConfig } from "swr";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { TCopilotAgentMonitor } from "@plane/types";
import { AgentMonitoringPanel } from "../agent-monitoring";

vi.mock(
  "@plane/i18n",
  async () => await import("../../../copilot/__tests__/test-i18n").then((module) => module.default)
);

const service = vi.hoisted(() => ({
  getAgentMonitoring: vi.fn(),
  updateCopilotAgentRule: vi.fn(),
}));
vi.mock("@plane/services", () => ({
  AICopilotService: class {
    getAgentMonitoring = service.getAgentMonitoring;
    updateCopilotAgentRule = service.updateCopilotAgentRule;
  },
}));

const row = (overrides: Partial<TCopilotAgentMonitor["rules"][number]> = {}) => ({
  rule_id: "rule-1",
  name: "Weekly digest",
  kind: "workspace",
  builtin_key: "weekly_digest",
  owner: { id: "u1", name: "Ada" },
  project_id: null,
  enabled: true,
  paused_code: "",
  paused_reason: "",
  runs: 4,
  succeeded: 3,
  failed: 1,
  paused: 0,
  skipped_budget: 0,
  tokens: 1200,
  tokens_today: 400,
  last_run_at: null,
  suggestions: 3,
  accepted: 1,
  rejected: 2,
  expired: 0,
  pending: 0,
  answered: 3,
  acceptance_rate: 0.3333,
  consecutive_failures: 0,
  ...overrides,
});

const monitor = (overrides: Partial<TCopilotAgentMonitor> = {}): TCopilotAgentMonitor => ({
  days: 7,
  since: "2026-12-15T00:00:00Z",
  rules: [row()],
  totals: {
    rules: 1,
    paused_rules: 0,
    runs: 4,
    succeeded: 3,
    failed: 1,
    paused: 0,
    skipped_budget: 0,
    tokens: 1200,
    suggestions: 3,
    accepted: 1,
    rejected: 2,
    expired: 0,
    pending: 0,
    acceptance_rate: 0.3333,
  },
  top_rejected: [
    { rule_id: "rule-1", name: "Weekly digest", rejected: 2, accepted: 1, suggestions: 3, acceptance_rate: 0.3333 },
  ],
  paused: [],
  budget: { daily_tokens: 10000, tokens_today: 400 },
  viewer: { is_admin: true },
  ...overrides,
});

const renderPanel = async (data = monitor()) => {
  service.getAgentMonitoring.mockResolvedValue(data);
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <AgentMonitoringPanel workspaceSlug="acme" />
    </SWRConfig>
  );
  await screen.findByTestId("agent-monitoring");
};

describe("AgentMonitoringPanel", () => {
  beforeEach(() => {
    cleanup();
    service.getAgentMonitoring.mockReset();
    service.updateCopilotAgentRule.mockReset();
  });

  it("shows runs, failures, tokens and the approval rate", async () => {
    await renderPanel();

    const table = screen.getByTestId("agent-monitoring-rules");
    expect(table.textContent).toContain("Weekly digest");
    expect(table.textContent).toContain("3 (1/2)");
    expect(table.textContent).toContain("33%");
    expect(table.textContent).toContain("1,200");
  });

  it("shows how much of today's agent budget is spent", async () => {
    await renderPanel();

    expect(screen.getByTestId("agent-monitoring-budget").textContent).toContain("400");
    expect(screen.getByTestId("agent-monitoring-budget").textContent).toContain("10,000");
  });

  it("says when no agent budget is set", async () => {
    await renderPanel(monitor({ budget: { daily_tokens: null, tokens_today: 0 } }));

    expect(screen.getByTestId("agent-monitoring-budget").textContent).toMatch(/No daily agent budget/);
  });

  it("shows a rule that paused itself with its reason", async () => {
    await renderPanel(
      monitor({
        paused: [
          {
            rule_id: "rule-2",
            name: "Stale work",
            paused_code: "disabled",
            paused_reason: "Paused after failing 3 runs in a row.",
          },
        ],
      })
    );

    expect(screen.getByTestId("agent-monitoring-paused").textContent).toContain(
      "Paused after failing 3 runs in a row."
    );
  });

  it("lists the most rejected rules so they can be tuned", async () => {
    await renderPanel();

    const top = screen.getByTestId("agent-monitoring-top-rejected");
    expect(top.textContent).toContain("Weekly digest");
    expect(top.textContent).toContain("2 rejected");
  });

  it("pauses a noisy rule from the panel", async () => {
    const user = userEvent.setup();
    service.updateCopilotAgentRule.mockResolvedValue({});
    await renderPanel();

    await user.click(screen.getByTestId("agent-monitoring-pause-rule-1"));

    await waitFor(() => expect(service.updateCopilotAgentRule).toHaveBeenCalledWith("acme", "rule-1", { pause: true }));
  });

  it("says so when nothing ran", async () => {
    await renderPanel(monitor({ rules: [], top_rejected: [], totals: { ...monitor().totals, rules: 0, runs: 0 } }));

    expect(screen.getByText("No agent has run in this period.")).toBeTruthy();
  });
});
