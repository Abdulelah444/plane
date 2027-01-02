/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  WorkspaceBudgetsSection,
  WorkspaceInlineAISection,
  WorkspaceSafetySection,
  WorkspaceStepTitlesSection,
  WorkspaceVersionHistorySection,
} from "../copilot-sections";

const toast = vi.hoisted(() => vi.fn());
vi.mock("@plane/blocks/toast", () => ({ setToast: toast }));

const service = vi.hoisted(() => ({
  getWorkspaceAgentSettings: vi.fn(),
  updateWorkspaceAgentSettings: vi.fn(),
}));
vi.mock("@plane/services", () => ({
  AICopilotService: class {
    getWorkspaceAgentSettings = service.getWorkspaceAgentSettings;
    updateWorkspaceAgentSettings = service.updateWorkspaceAgentSettings;
  },
}));

const surface = (overrides: Record<string, unknown> = {}) => ({
  rich_results: true,
  sources: true,
  insert_into_page: true,
  inline_entries: true,
  comments: true,
  create_form: true,
  chat_slash: true,
  ...overrides,
});

const safety = (overrides: Record<string, unknown> = {}) => ({
  plan_threshold_cards: 3,
  plan_threshold_items: 20,
  max_items_per_change: 500,
  defaults: { plan_threshold_cards: 3, plan_threshold_items: 20, max_items_per_change: 500 },
  ...overrides,
});

const budgets = (overrides: Record<string, unknown> = {}) => ({
  workspace_token_budget: null as number | null,
  user_token_budget: null as number | null,
  ...overrides,
});

const versionHistory = (overrides: Record<string, unknown> = {}) => ({
  limit: 20,
  instance_limit: 20,
  dedup_window_seconds: 600,
  range: { min: 1, max: 1000, window_min: 1, window_max: 86400 },
  ...overrides,
});

beforeEach(() => {
  toast.mockReset();
  service.updateWorkspaceAgentSettings.mockReset();
  service.updateWorkspaceAgentSettings.mockImplementation(async (_slug, data) => data);
});

afterEach(cleanup);

describe("WorkspaceInlineAISection", () => {
  it("shows every surface with its plain explanation", () => {
    render(
      <WorkspaceInlineAISection
        workspaceSlug="ws"
        isAdmin
        surfaces={surface()}
        explanations={{ comments: "Offer help writing comments." }}
        onSaved={vi.fn()}
      />
    );

    expect(screen.getByText("Helping write comments")).toBeTruthy();
    expect(screen.getByText("Offer help writing comments.")).toBeTruthy();
    // Every surface row is present.
    expect(screen.getByTestId("surface-row-chat_slash")).toBeTruthy();
  });

  it("saves the switch an admin flips", async () => {
    const user = userEvent.setup();
    const onSaved = vi.fn();
    render(
      <WorkspaceInlineAISection workspaceSlug="ws" isAdmin surfaces={surface()} explanations={{}} onSaved={onSaved} />
    );

    await user.click(screen.getByLabelText("Helping write comments"));
    await user.click(screen.getByText("Save inline AI"));

    expect(service.updateWorkspaceAgentSettings).toHaveBeenCalledWith("ws", {
      surfaces: expect.objectContaining({ comments: false }),
    });
    expect(onSaved).toHaveBeenCalled();
  });

  it("keeps a member's switches read-only", () => {
    render(
      <WorkspaceInlineAISection
        workspaceSlug="ws"
        isAdmin={false}
        surfaces={surface()}
        explanations={{}}
        onSaved={vi.fn()}
      />
    );

    expect((screen.getByLabelText("Helping write comments") as HTMLInputElement).disabled).toBe(true);
    expect(screen.queryByText("Save inline AI")).toBeNull();
  });

  it("reports a failed save instead of pretending it worked", async () => {
    const user = userEvent.setup();
    service.updateWorkspaceAgentSettings.mockRejectedValueOnce({ error: "nope" });
    const onSaved = vi.fn();
    render(
      <WorkspaceInlineAISection workspaceSlug="ws" isAdmin surfaces={surface()} explanations={{}} onSaved={onSaved} />
    );

    await user.click(screen.getByLabelText("At-mentions and slash commands"));
    await user.click(screen.getByText("Save inline AI"));

    expect(onSaved).not.toHaveBeenCalled();
    expect(toast).toHaveBeenCalledWith(expect.objectContaining({ type: "error" }));
  });
});

describe("WorkspaceSafetySection", () => {
  it("shows the defaults as hints", () => {
    render(<WorkspaceSafetySection workspaceSlug="ws" isAdmin safety={safety()} onSaved={vi.fn()} />);

    expect(screen.getByText("3 by default.")).toBeTruthy();
    expect(screen.getByText(/500 by default/)).toBeTruthy();
  });

  it("saves a raised cap", async () => {
    const user = userEvent.setup();
    const onSaved = vi.fn();
    render(<WorkspaceSafetySection workspaceSlug="ws" isAdmin safety={safety()} onSaved={onSaved} />);

    const field = screen.getByTestId("safety-max-items") as HTMLInputElement;
    await user.tripleClick(field);
    await user.keyboard("250");
    await user.click(screen.getByText("Save safety"));

    expect(service.updateWorkspaceAgentSettings).toHaveBeenCalledWith("ws", {
      safety: expect.objectContaining({ max_items_per_change: 250 }),
    });
    expect(onSaved).toHaveBeenCalled();
  });
});

describe("WorkspaceBudgetsSection", () => {
  it("shows 0 for an unset (unlimited) cap", () => {
    render(<WorkspaceBudgetsSection workspaceSlug="ws" isAdmin budgets={budgets()} onSaved={vi.fn()} />);

    expect((screen.getByTestId("budget-workspace") as HTMLInputElement).value).toBe("0");
  });

  it("clears a cap back to unlimited by setting it to 0", async () => {
    const user = userEvent.setup();
    render(
      <WorkspaceBudgetsSection
        workspaceSlug="ws"
        isAdmin
        budgets={budgets({ user_token_budget: 5000 })}
        onSaved={vi.fn()}
      />
    );

    const field = screen.getByTestId("budget-user") as HTMLInputElement;
    await user.clear(field);
    await user.type(field, "0");
    await user.click(screen.getByText("Save usage limits"));

    expect(service.updateWorkspaceAgentSettings).toHaveBeenCalledWith(
      "ws",
      expect.objectContaining({
        budgets: expect.objectContaining({ user_token_budget: null }),
      })
    );
  });

  it("saves the agents' own daily cap with the other two", async () => {
    const user = userEvent.setup();
    const onSaved = vi.fn();
    service.updateWorkspaceAgentSettings.mockResolvedValue({
      budgets: budgets(),
      agent_daily_tokens: 5000,
    });
    render(
      <WorkspaceBudgetsSection workspaceSlug="ws" isAdmin budgets={budgets()} agentBudget={null} onSaved={onSaved} />
    );

    const field = screen.getByTestId("budget-agents") as HTMLInputElement;
    expect(field.value).toBe("0");
    await user.type(field, "5000");
    await user.click(screen.getByText("Save usage limits"));

    expect(service.updateWorkspaceAgentSettings).toHaveBeenCalledWith("ws", {
      budgets: { workspace_token_budget: null, user_token_budget: null },
      agent_daily_tokens: 5000,
    });
    expect(onSaved).toHaveBeenCalledWith(budgets(), 5000);
  });
});

describe("WorkspaceStepTitlesSection", () => {
  beforeEach(() => {
    service.updateWorkspaceAgentSettings.mockReset();
    toast.mockReset();
  });

  it("is off, and shows no save button until it is changed", () => {
    render(<WorkspaceStepTitlesSection workspaceSlug="ws" isAdmin enabled={false} onSaved={vi.fn()} />);

    expect((screen.getByTestId("llm-step-titles") as HTMLInputElement).checked).toBe(false);
    expect(screen.queryByText("Save step titles")).toBeNull();
  });

  it("saves the switch as the one boolean the server expects", async () => {
    const user = userEvent.setup();
    const onSaved = vi.fn();
    service.updateWorkspaceAgentSettings.mockResolvedValue({ llm_step_titles: true });
    render(<WorkspaceStepTitlesSection workspaceSlug="ws" isAdmin enabled={false} onSaved={onSaved} />);

    await user.click(screen.getByTestId("llm-step-titles"));
    await user.click(screen.getByText("Save step titles"));

    expect(service.updateWorkspaceAgentSettings).toHaveBeenCalledWith("ws", { llm_step_titles: true });
    expect(onSaved).toHaveBeenCalledWith(true);
  });

  it("locks the switch for a member who may not change it", () => {
    render(<WorkspaceStepTitlesSection workspaceSlug="ws" isAdmin={false} enabled onSaved={vi.fn()} />);

    expect((screen.getByTestId("llm-step-titles") as HTMLInputElement).disabled).toBe(true);
  });
});

describe("WorkspaceVersionHistorySection", () => {
  it("shows the current cap, the instance default and the dedup window", () => {
    render(
      <WorkspaceVersionHistorySection workspaceSlug="ws" isAdmin versionHistory={versionHistory()} onSaved={vi.fn()} />
    );

    expect((screen.getByTestId("version-history-limit") as HTMLInputElement).value).toBe("20");
    expect(screen.getByText(/20 by default/)).toBeTruthy();
    // The window is described in plain words, not raw seconds.
    expect(screen.getByTestId("version-history-window").textContent).toBe("10 minutes");
  });

  it("saves a raised cap", async () => {
    const user = userEvent.setup();
    const onSaved = vi.fn();
    render(
      <WorkspaceVersionHistorySection workspaceSlug="ws" isAdmin versionHistory={versionHistory()} onSaved={onSaved} />
    );

    const field = screen.getByTestId("version-history-limit") as HTMLInputElement;
    await user.tripleClick(field);
    await user.keyboard("35");
    await user.click(screen.getByTestId("version-history-save"));

    expect(service.updateWorkspaceAgentSettings).toHaveBeenCalledWith("ws", { version_history: { limit: 35 } });
    expect(onSaved).toHaveBeenCalled();
  });

  it("resets to the instance default with null", async () => {
    const user = userEvent.setup();
    render(
      <WorkspaceVersionHistorySection
        workspaceSlug="ws"
        isAdmin
        versionHistory={versionHistory({ limit: 5, instance_limit: 20 })}
        onSaved={vi.fn()}
      />
    );

    await user.click(screen.getByText("Reset to the instance default (20)"));

    expect(service.updateWorkspaceAgentSettings).toHaveBeenCalledWith("ws", { version_history: { limit: null } });
  });

  it("keeps a member's view read-only", () => {
    render(
      <WorkspaceVersionHistorySection
        workspaceSlug="ws"
        isAdmin={false}
        versionHistory={versionHistory()}
        onSaved={vi.fn()}
      />
    );

    // No save affordance, and no reset link, for someone who cannot change it.
    expect(screen.queryByTestId("version-history-save")).toBeNull();
    expect(screen.queryByText(/Reset to the instance default/)).toBeNull();
  });
});
