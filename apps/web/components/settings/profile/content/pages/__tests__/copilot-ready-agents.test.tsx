/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { SWRConfig } from "swr";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { TCopilotEffectiveAgentSettings } from "@plane/types";
import { CopilotReadyAgents } from "../copilot-ready-agents";

vi.mock(
  "@plane/i18n",
  async () => await import("@/components/copilot/__tests__/test-i18n").then((module) => module.default)
);

const toast = vi.hoisted(() => vi.fn());
vi.mock("@plane/blocks/toast", () => ({ setToast: toast }));

const service = vi.hoisted(() => ({
  getCopilotBuiltinAgents: vi.fn(),
  addCopilotBuiltinAgent: vi.fn(),
  fetchProjects: vi.fn(),
}));
vi.mock("@plane/services", () => ({
  AICopilotService: class {
    getCopilotBuiltinAgents = service.getCopilotBuiltinAgents;
    addCopilotBuiltinAgent = service.addCopilotBuiltinAgent;
  },
}));
vi.mock("@/hooks/store/use-project", () => ({
  useProject: () => ({ fetchProjects: service.fetchProjects }),
}));

const builtins = (overrides: Partial<TCopilotEffectiveAgentSettings> = {}): TCopilotEffectiveAgentSettings => ({
  workspace: {
    agents_enabled: true,
    approval_policy: "admins_only",
    members_can_approve: false,
    members_can_create_rules: true,
    is_admin: false,
    is_member: true,
  },
  project: { project_id: null, agents_enabled: true },
  personal: { suggest_only_agents: true, user_token_budget: null },
  agents: [
    {
      key: "weekly_digest",
      label: "Weekly digest",
      description: "Writes a short summary of what moved.",
      workspace_enabled: true,
      project_enabled: true,
      enabled: true,
      preferences: ["digest_frequency", "digest_page"],
    },
    {
      key: "stale_work",
      label: "Stale work",
      description: "Finds started work that has not moved in a while.",
      workspace_enabled: true,
      project_enabled: true,
      enabled: true,
      preferences: ["stale_days"],
    },
  ],
  permissions: {
    can_approve: false,
    can_create_workspace: false,
    can_create_personal: true,
    can_manage_workspace_agents: false,
    can_manage_project_agents: false,
  },
  ...overrides,
});

const renderReady = async (data = builtins(), projects: { id: string; name: string }[] = []) => {
  service.getCopilotBuiltinAgents.mockResolvedValue(data);
  service.addCopilotBuiltinAgent.mockResolvedValue({ id: "rule-1" });
  service.fetchProjects.mockResolvedValue(projects);
  // A fresh SWR cache per test, so one test's payload never leaks into the next.
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <CopilotReadyAgents workspaceSlug="acme" />
    </SWRConfig>
  );
  await screen.findByTestId("ready-agents");
};

describe("CopilotReadyAgents", () => {
  beforeEach(() => {
    cleanup();
    service.getCopilotBuiltinAgents.mockReset();
    service.addCopilotBuiltinAgent.mockReset();
    service.fetchProjects.mockReset();
    toast.mockReset();
  });

  it("adds the cycle report for the chosen project, and for none before that", async () => {
    const user = userEvent.setup();
    await renderReady(
      builtins({
        agents: [
          {
            key: "cycle_report",
            label: "Cycle report",
            description: "Reports how a cycle went when it ends.",
            workspace_enabled: true,
            project_enabled: true,
            enabled: true,
            preferences: [],
          },
        ],
      }),
      [{ id: "p1", name: "Launch" }]
    );
    const addButton = () => screen.getByTestId("ready-agent-add-cycle_report") as HTMLButtonElement;

    // A cycle report watches one project's cycles; with no project it never fires.
    expect(addButton().disabled).toBe(true);

    await screen.findByRole("option", { name: "Launch" });
    await user.selectOptions(screen.getByTestId("ready-agent-cycle-project"), "p1");
    await waitFor(() => expect(addButton().disabled).toBe(false));
    await user.click(addButton());

    await waitFor(() =>
      expect(service.addCopilotBuiltinAgent).toHaveBeenCalledWith("acme", {
        builtin_key: "cycle_report",
        project_id: "p1",
      })
    );
  });

  it("lists the built-ins the workspace offers, with their descriptions", async () => {
    await renderReady();

    expect(screen.getByTestId("ready-agent-weekly_digest").textContent).toContain("Weekly digest");
    expect(screen.getByText("Writes a short summary of what moved.")).toBeTruthy();
    expect(screen.getByTestId("ready-agent-stale_work").textContent).toContain("Stale work");
    expect(service.getCopilotBuiltinAgents).toHaveBeenCalledWith("acme");
  });

  it("adds the digest for the caller with the chosen frequency", async () => {
    const user = userEvent.setup();
    await renderReady();

    await user.click(screen.getByTestId("ready-agent-frequency-daily"));
    await user.click(screen.getByTestId("ready-agent-add-weekly_digest"));

    await waitFor(() =>
      expect(service.addCopilotBuiltinAgent).toHaveBeenCalledWith("acme", {
        builtin_key: "weekly_digest",
        digest_frequency: "daily",
      })
    );
    // The row re-reads the list and says it is on.
    expect(await screen.findByTestId("ready-agent-added")).toBeTruthy();
    expect(toast).not.toHaveBeenCalled();
  });

  it("sends no frequency for an agent that has none", async () => {
    const user = userEvent.setup();
    await renderReady();

    await user.click(screen.getByTestId("ready-agent-add-stale_work"));

    await waitFor(() =>
      expect(service.addCopilotBuiltinAgent).toHaveBeenCalledWith("acme", {
        builtin_key: "stale_work",
        stale_days: 7,
      })
    );
  });

  it("sends the days the person chose for stale work", async () => {
    const user = userEvent.setup();
    await renderReady();
    const days = screen.getByTestId("ready-agent-stale-days");

    // The shipped default is 7 and it is shown, not hidden.
    expect((days as HTMLInputElement).value).toBe("7");
    await user.clear(days);
    await user.type(days, "3");
    await user.click(screen.getByTestId("ready-agent-add-stale_work"));

    await waitFor(() =>
      expect(service.addCopilotBuiltinAgent).toHaveBeenCalledWith("acme", {
        builtin_key: "stale_work",
        stale_days: 3,
      })
    );
  });

  it("shows the days field only for an agent that offers one", async () => {
    await renderReady();

    expect(screen.getByTestId("ready-agent-stale-days")).toBeTruthy();
    // Only one such field: the digest has no days.
    expect(screen.getAllByTestId("ready-agent-stale-days")).toHaveLength(1);
  });

  it("shows the section only when the person may add an agent", async () => {
    const data = builtins();
    data.permissions = { ...data.permissions, can_create_personal: false };
    service.getCopilotBuiltinAgents.mockResolvedValue(data);
    render(
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
        <CopilotReadyAgents workspaceSlug="acme" />
      </SWRConfig>
    );

    await waitFor(() => expect(service.getCopilotBuiltinAgents).toHaveBeenCalled());
    expect(screen.queryByTestId("ready-agents")).toBeNull();
  });

  it("keeps a blocked row disabled and says who can change it", async () => {
    const data = builtins();
    data.workspace = { ...data.workspace, agents_enabled: false };
    await renderReady(data);

    const button = screen.getByTestId("ready-agent-add-weekly_digest") as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    expect(screen.getAllByText(/switched agents off for this workspace/).length).toBeGreaterThan(0);
  });

  it("shows save errors with the shared copy", async () => {
    const user = userEvent.setup();
    await renderReady();
    service.addCopilotBuiltinAgent.mockRejectedValue({ error: "You cannot turn this agent on here." });

    await user.click(screen.getByTestId("ready-agent-add-weekly_digest"));

    await waitFor(() =>
      expect(toast).toHaveBeenCalledWith({
        type: "error",
        title: "Error",
        message: "You cannot turn this agent on here.",
      })
    );
  });
});
