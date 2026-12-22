/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { SWRConfig } from "swr";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { TWorkspaceAgentSettings } from "@plane/types";
import { WorkspaceAgentsSettings } from "../agents-settings";

vi.mock(
  "@plane/i18n",
  async () => await import("../../../copilot/__tests__/test-i18n").then((module) => module.default)
);

const toast = vi.hoisted(() => vi.fn());
vi.mock("@plane/blocks/toast", () => ({ setToast: toast }));

const service = vi.hoisted(() => ({
  getWorkspaceAgentSettings: vi.fn(),
  updateWorkspaceAgentSettings: vi.fn(),
  getAgentMonitoring: vi.fn(),
  updateCopilotAgentRule: vi.fn(),
}));
vi.mock("@plane/services", () => ({
  AICopilotService: class {
    getWorkspaceAgentSettings = service.getWorkspaceAgentSettings;
    updateWorkspaceAgentSettings = service.updateWorkspaceAgentSettings;
    getAgentMonitoring = service.getAgentMonitoring;
    updateCopilotAgentRule = service.updateCopilotAgentRule;
  },
}));

const settings = (overrides: Partial<TWorkspaceAgentSettings> = {}): TWorkspaceAgentSettings => ({
  agent_approval_policy: "admins_only",
  policies: ["admins_only", "admins_and_members"],
  agents_enabled: true,
  members_can_create_rules: true,
  builtins: [
    { key: "weekly_digest", label: "Weekly digest", description: "A summary of the week.", enabled: true },
    { key: "stale_work", label: "Stale work", description: "Nudges work that has not moved.", enabled: false },
  ],
  ...overrides,
});

const monitoring = () => ({
  days: 7,
  since: "2026-12-15T00:00:00Z",
  rules: [],
  totals: {
    rules: 0,
    paused_rules: 0,
    runs: 0,
    succeeded: 0,
    failed: 0,
    paused: 0,
    skipped_budget: 0,
    tokens: 0,
    suggestions: 0,
    accepted: 0,
    rejected: 0,
    expired: 0,
    pending: 0,
    acceptance_rate: null,
  },
  top_rejected: [],
  paused: [],
  budget: { daily_tokens: null, tokens_today: 0 },
  viewer: { is_admin: true },
});

const renderSettings = async (data = settings(), isAdmin = true) => {
  service.getWorkspaceAgentSettings.mockResolvedValue(data);
  service.updateWorkspaceAgentSettings.mockResolvedValue(data);
  service.getAgentMonitoring.mockResolvedValue(monitoring());
  // A fresh SWR cache per test, so one test's payload never leaks into the next.
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <WorkspaceAgentsSettings workspaceSlug="acme" isAdmin={isAdmin} />
    </SWRConfig>
  );
  await screen.findByTestId("workspace-agents-settings");
};

describe("WorkspaceAgentsSettings", () => {
  beforeEach(() => {
    cleanup();
    service.getWorkspaceAgentSettings.mockReset();
    service.updateWorkspaceAgentSettings.mockReset();
    service.getAgentMonitoring.mockReset();
    toast.mockReset();
  });

  it("shows every switch with its one-line plain explanation", async () => {
    await renderSettings();

    expect(screen.getByText("Let agents run")).toBeTruthy();
    expect(screen.getByText(/Turning this off stops every agent straight away/)).toBeTruthy();
    expect(screen.getByText("Let members create their own agents")).toBeTruthy();
    expect(screen.getByText(/When off, only admins can add agents/)).toBeTruthy();
    expect(screen.getByText("Who can approve what an agent suggests")).toBeTruthy();
    // Each offered built-in carries its description too.
    expect(screen.getByText("A summary of the week.")).toBeTruthy();
  });

  it("turns agents off with the master switch", async () => {
    const user = userEvent.setup();
    service.updateWorkspaceAgentSettings.mockResolvedValue(settings({ agents_enabled: false }));
    await renderSettings();

    await user.click(screen.getByTestId("agents-master-switch"));

    await waitFor(() =>
      expect(service.updateWorkspaceAgentSettings).toHaveBeenCalledWith("acme", { agents_enabled: false })
    );
    expect(toast).not.toHaveBeenCalled();
  });

  it("changes who may approve suggestions", async () => {
    const user = userEvent.setup();
    service.updateWorkspaceAgentSettings.mockResolvedValue(settings({ agent_approval_policy: "admins_and_members" }));
    await renderSettings();

    await user.click(screen.getByTestId("agents-policy-admins_and_members"));

    await waitFor(() =>
      expect(service.updateWorkspaceAgentSettings).toHaveBeenCalledWith("acme", {
        agent_approval_policy: "admins_and_members",
      })
    );
  });

  it("sends the full offered list when a built-in is switched off", async () => {
    const user = userEvent.setup();
    // The server echoes the new state, so the screen shows the digest off after saving.
    service.updateWorkspaceAgentSettings.mockResolvedValue(
      settings({
        builtins: [
          { key: "weekly_digest", label: "Weekly digest", description: "A summary of the week.", enabled: false },
          { key: "stale_work", label: "Stale work", description: "Nudges work that has not moved.", enabled: false },
        ],
      })
    );
    await renderSettings();

    // "weekly_digest" starts offered; clicking it switches it off.
    await user.click(screen.getByTestId("agents-builtin-weekly_digest"));

    await waitFor(() => expect(service.updateWorkspaceAgentSettings).toHaveBeenCalledWith("acme", { builtins: [] }));
  });

  it("offers no control to someone who is not an admin", async () => {
    await renderSettings(settings(), false);

    expect((screen.getByTestId("agents-master-switch") as HTMLInputElement).disabled).toBe(true);
    expect((screen.getByTestId("agents-builtin-weekly_digest") as HTMLInputElement).disabled).toBe(true);
    expect(screen.getByText("Only a workspace admin can change these settings.")).toBeTruthy();
  });

  it("says so plainly when a save fails", async () => {
    const user = userEvent.setup();
    // Render first (renderSettings stubs the update), then make the next save fail.
    await renderSettings();
    service.updateWorkspaceAgentSettings.mockRejectedValue({ error: "The setting could not be saved." });

    await user.click(screen.getByTestId("agents-master-switch"));

    await waitFor(() =>
      expect(toast).toHaveBeenCalledWith(
        expect.objectContaining({ type: "error", message: "The setting could not be saved." })
      )
    );
  });
  it("reports the runs the kill switch stopped", async () => {
    const user = userEvent.setup();
    await renderSettings();
    service.updateWorkspaceAgentSettings.mockResolvedValue({ ...settings({ agents_enabled: false }), runs_stopped: 3 });

    await user.click(screen.getByTestId("agents-master-switch"));

    await waitFor(() =>
      expect(toast).toHaveBeenCalledWith(
        expect.objectContaining({ type: "success", message: "Stopped 3 runs that were waiting or in progress." })
      )
    );
  });

  it("saves the daily agent budget when the field is left", async () => {
    const user = userEvent.setup();
    await renderSettings(settings({ agent_daily_tokens: null, max_agent_daily_tokens: 100000000 }));
    service.updateWorkspaceAgentSettings.mockResolvedValue(settings({ agent_daily_tokens: 5000 }));

    const input = screen.getByTestId("agents-budget-input");
    await user.clear(input);
    await user.type(input, "5000");
    await user.tab();

    await waitFor(() =>
      expect(service.updateWorkspaceAgentSettings).toHaveBeenCalledWith("acme", { agent_daily_tokens: 5000 })
    );
  });

  it("shows what the agents did in the monitoring panel", async () => {
    await renderSettings();

    expect(await screen.findByTestId("agent-monitoring")).toBeTruthy();
  });
});
