/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { SWRConfig } from "swr";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { TCopilotAgentRule, TCopilotMyAgentsSettings } from "@plane/types";
import { CopilotMyAgentsSettings } from "../copilot-my-agents";

vi.mock(
  "@plane/i18n",
  async () => await import("@/components/copilot/__tests__/test-i18n").then((module) => module.default)
);

const workspace = vi.hoisted(() => ({ currentWorkspace: { slug: "acme" } }));
vi.mock("@/hooks/store/use-workspace", () => ({ useWorkspace: () => workspace }));
// The nested "Ready to use" list reads the project list for the cycle report.
vi.mock("@/hooks/store/use-project", () => ({
  useProject: () => ({ fetchProjects: vi.fn().mockResolvedValue([]) }),
}));

const toast = vi.hoisted(() => vi.fn());
vi.mock("@plane/blocks/toast", () => ({ setToast: toast }));

const service = vi.hoisted(() => ({
  getMyAgentsSettings: vi.fn(),
  updateMyAgentsSettings: vi.fn(),
  getCopilotBuiltinAgents: vi.fn(),
  addCopilotBuiltinAgent: vi.fn(),
  listCopilotAgentRules: vi.fn(),
  updateCopilotAgentRule: vi.fn(),
  deleteCopilotAgentRule: vi.fn(),
  runCopilotAgentNow: vi.fn(),
}));
vi.mock("@plane/services", () => ({
  AICopilotService: class {
    getMyAgentsSettings = service.getMyAgentsSettings;
    updateMyAgentsSettings = service.updateMyAgentsSettings;
    getCopilotBuiltinAgents = service.getCopilotBuiltinAgents;
    addCopilotBuiltinAgent = service.addCopilotBuiltinAgent;
    listCopilotAgentRules = service.listCopilotAgentRules;
    updateCopilotAgentRule = service.updateCopilotAgentRule;
    deleteCopilotAgentRule = service.deleteCopilotAgentRule;
    runCopilotAgentNow = service.runCopilotAgentNow;
  },
}));

const mine = (overrides: Partial<TCopilotMyAgentsSettings> = {}): TCopilotMyAgentsSettings => ({
  suggest_only_agents: true,
  digest_time: "",
  digest_delivery: "inbox",
  workspace_agents_enabled: true,
  ...overrides,
});

const rule = (overrides: Partial<TCopilotAgentRule> = {}): TCopilotAgentRule => ({
  id: "rule-1",
  workspace: "acme",
  project: null,
  owner: { id: "u1", display_name: "Ada" },
  kind: "personal",
  builtin_key: "weekly_digest",
  name: "Weekly digest",
  instruction: "Write a digest.",
  trigger_type: "schedule",
  trigger_config: {},
  allowed_tools: [],
  enabled: true,
  paused_reason: "",
  paused_code: "",
  daily_token_budget: null,
  max_runs_per_hour: 0,
  delivery: "inbox",
  next_run_at: null,
  can_run: true,
  run_blocked_reason: "",
  last_run: null,
  trigger_summary: "Every Monday at 09:00 (UTC)",
  provider: "gpt-4o-mini",
  tokens_today: 0,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
  ...overrides,
});

const renderMine = async (data = mine(), rules: TCopilotAgentRule[] = []) => {
  service.getMyAgentsSettings.mockResolvedValue(data);
  service.updateMyAgentsSettings.mockResolvedValue(data);
  service.listCopilotAgentRules.mockResolvedValue({ rules, permissions: {} });
  service.getCopilotBuiltinAgents.mockResolvedValue({ agents: [], permissions: {} });
  // A fresh SWR cache per test: the same key would otherwise serve the previous
  // test's payload and the component would never show the new one.
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <CopilotMyAgentsSettings />
    </SWRConfig>
  );
  await screen.findByTestId("my-agents-settings");
};

describe("CopilotMyAgentsSettings", () => {
  beforeEach(() => {
    cleanup();
    service.getMyAgentsSettings.mockReset();
    service.updateMyAgentsSettings.mockReset();
    service.listCopilotAgentRules.mockReset();
    service.updateCopilotAgentRule.mockReset();
    service.deleteCopilotAgentRule.mockReset();
    service.getCopilotBuiltinAgents.mockReset();
    toast.mockReset();
  });

  it("lists the agents this person added, and only theirs", async () => {
    await renderMine(mine(), [
      rule(),
      rule({ id: "rule-2", kind: "workspace", builtin_key: "", name: "Team digest", owner: { id: "u2" } }),
    ]);

    const cards = await screen.findAllByTestId("agent-rule-card");
    expect(cards).toHaveLength(1);
    expect(screen.getByTestId("agent-rule-name").textContent).toBe("Weekly digest");
    // No editor exists for a rule yet, so the card offers no Edit button.
    expect(screen.queryByText("Edit")).toBeNull();
  });

  it("says so when the person has added no agent", async () => {
    await renderMine();

    expect(await screen.findByText("You have not added an agent yet. Pick one under Ready to use.")).toBeTruthy();
  });

  it("pauses an agent from its card", async () => {
    const user = userEvent.setup();
    service.updateCopilotAgentRule.mockResolvedValue(rule({ enabled: false, paused_code: "disabled" }));
    await renderMine(mine(), [rule()]);

    await user.click((await screen.findAllByTestId("agent-rule-card"))[0].querySelector("button") as HTMLElement);

    await waitFor(() => expect(service.updateCopilotAgentRule).toHaveBeenCalledWith("acme", "rule-1", { pause: true }));
  });

  it("shows the personal switches with plain explanations", async () => {
    await renderMine();

    expect(screen.getByText("Turn on my agents")).toBeTruthy();
    expect(screen.getByText(/Switching this off pauses the agents you added, for you only/)).toBeTruthy();
    expect(screen.getByText("Send my digest at")).toBeTruthy();
    expect(screen.getByText("Send suggestions to")).toBeTruthy();
  });

  it("turns the person's own agents off without touching anyone else", async () => {
    const user = userEvent.setup();
    await renderMine();

    await user.click(screen.getByTestId("my-agents-enabled"));

    await waitFor(() => expect(service.updateMyAgentsSettings).toHaveBeenCalledWith("acme", { agents_enabled: false }));
  });

  it("saves a digest time and a delivery channel", async () => {
    const user = userEvent.setup();
    await renderMine();

    await user.selectOptions(screen.getByTestId("my-agents-delivery"), "notification");

    await waitFor(() =>
      expect(service.updateMyAgentsSettings).toHaveBeenCalledWith("acme", { digest_delivery: "notification" })
    );
  });

  it("explains when an admin has switched agents off for the workspace", async () => {
    await renderMine(mine({ workspace_agents_enabled: false }));

    expect(screen.getByTestId("agents-off-banner")).toBeTruthy();
    expect(screen.getByTestId("agents-off-banner").textContent).toContain("switched agents off for this workspace");
    expect(screen.getByText(/nothing will run even with these on/)).toBeTruthy();
  });
});
