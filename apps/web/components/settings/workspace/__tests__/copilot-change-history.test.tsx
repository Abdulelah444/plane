/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { TAICopilotChange } from "@plane/types";
import { CopilotChangeHistory } from "../copilot-change-history";

vi.mock("@plane/i18n", async () => await import("../../../copilot/__tests__/test-i18n").then((m) => m.default));

const { getCopilotChangeHistory, undoProposal } = vi.hoisted(() => ({
  getCopilotChangeHistory: vi.fn(),
  undoProposal: vi.fn(),
}));

vi.mock("@plane/services", () => ({
  AICopilotService: class {
    getCopilotChangeHistory = getCopilotChangeHistory;
    undoProposal = undoProposal;
  },
}));

const change = (overrides: Partial<TAICopilotChange> = {}): TAICopilotChange => ({
  id: "proposal-1",
  tool: "update_work_item",
  description: "Set priority to high on PROJ-12",
  source: "chat",
  status: "applied",
  affected_count: 1,
  project_id: "project-1",
  preview_diff: null,
  plan_id: null,
  session_id: "session-1",
  message_id: null,
  created_at: "2026-12-21T10:00:00+00:00",
  decided_at: "2026-12-21T10:00:00+00:00",
  undone_at: null,
  user: { id: "user-1", email: "a@plane.so", display_name: "Ada" },
  ...overrides,
});

describe("CopilotChangeHistory", () => {
  beforeEach(() => {
    getCopilotChangeHistory.mockReset();
    undoProposal.mockReset();
  });

  it("lists applied changes with who, what and an undo affordance", async () => {
    getCopilotChangeHistory.mockResolvedValue({
      changes: [change()],
      total: 1,
      page: 1,
      page_size: 50,
      has_more: false,
    });

    render(<CopilotChangeHistory workspaceSlug="ws-list" />);

    expect(await screen.findByTestId("change-history-row")).toBeTruthy();
    expect(screen.getByText("Ada")).toBeTruthy();
    expect(screen.getByText("Set priority to high on PROJ-12")).toBeTruthy();
    expect(screen.getByRole("button", { name: /undo/i })).toBeTruthy();
  });

  it("shows the empty state when there are no changes", async () => {
    getCopilotChangeHistory.mockResolvedValue({ changes: [], total: 0, page: 1, page_size: 50, has_more: false });

    render(<CopilotChangeHistory workspaceSlug="ws-empty" />);

    expect(await screen.findByText(/no changes yet/i)).toBeTruthy();
  });

  it("undoes an applied change and re-fetches the list", async () => {
    getCopilotChangeHistory.mockResolvedValue({
      changes: [change()],
      total: 1,
      page: 1,
      page_size: 50,
      has_more: false,
    });
    undoProposal.mockResolvedValue({ undone: true });

    render(<CopilotChangeHistory workspaceSlug="ws-undo" />);
    const row = await screen.findByTestId("change-history-row");
    const button = within(row).getByRole("button", { name: /undo/i });

    await userEvent.click(button);

    expect(undoProposal).toHaveBeenCalledWith("ws-undo", "proposal-1");
    // The list re-fetches after the undo so the row reflects the server's state.
    await vi.waitFor(() => expect(getCopilotChangeHistory).toHaveBeenCalledTimes(2));
  });

  it("does not offer undo for a change that was already undone", async () => {
    getCopilotChangeHistory.mockResolvedValue({
      changes: [change({ undone_at: "2026-12-21T11:00:00+00:00" })],
      total: 1,
      page: 1,
      page_size: 50,
      has_more: false,
    });

    render(<CopilotChangeHistory workspaceSlug="ws-undone" />);

    const row = await screen.findByTestId("change-history-row");
    expect(within(row).queryByRole("button", { name: /undo/i })).toBeNull();
    expect(within(row).getByText(/undone/i)).toBeTruthy();
  });

  it("passes the source and status filters to the list endpoint", async () => {
    getCopilotChangeHistory.mockResolvedValue({ changes: [], total: 0, page: 1, page_size: 50, has_more: false });

    render(<CopilotChangeHistory workspaceSlug="ws-filters" />);
    await screen.findByTestId("change-history-source-filter");

    await userEvent.selectOptions(screen.getByTestId("change-history-source-filter"), "rule");
    await userEvent.selectOptions(screen.getByTestId("change-history-status-filter"), "true");

    await vi.waitFor(() => {
      const lastCall = getCopilotChangeHistory.mock.calls.at(-1);
      expect(lastCall?.[1]).toMatchObject({ source: "rule", undone: true });
    });
  });
});
