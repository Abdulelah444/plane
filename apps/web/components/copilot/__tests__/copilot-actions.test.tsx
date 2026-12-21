/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { TCopilotTurn } from "@/store/copilot.store";
import { CopilotActions } from "../copilot-actions";

// The batch card reads `approve`, `reject`, `skip`, `repropose`, `undo` and
// `redo` from the copilot store; the create-work-items form reads the
// project-state and module stores for its dropdowns.
const copilot = vi.hoisted(() => ({
  approve: vi.fn(),
  reject: vi.fn(),
  skip: vi.fn(),
  repropose: vi.fn(),
  undo: vi.fn(),
  redo: vi.fn(),
}));

const projectState = vi.hoisted(() => ({
  fetchProjectStates: vi.fn(),
  getProjectStates: vi.fn(() => []),
}));

const moduleStore = vi.hoisted(() => ({
  fetchModules: vi.fn(),
  getProjectModuleIds: vi.fn(() => []),
  getModuleNameById: vi.fn((id: string) => id),
}));

vi.mock("@/hooks/store/use-copilot", () => ({ useCopilot: () => copilot }));
vi.mock("@/hooks/store/use-project-state", () => ({ useProjectState: () => projectState }));
vi.mock("@/hooks/store/use-module", () => ({ useModule: () => moduleStore }));

type Action = TCopilotTurn["actions"][number];

const createAction = (id: string, itemName: string, description: string): Action =>
  ({
    id,
    tool: "create_work_items",
    arguments: { project_id: "proj-1", items: [{ name: itemName, priority: "low" }] },
    description,
    status: "waiting",
    editable_fields: ["mode", "items"],
  }) as Action;

describe("CopilotActions batch card", () => {
  beforeEach(() => {
    copilot.approve.mockClear();
    copilot.reject.mockClear();
    copilot.skip.mockClear();
  });

  it("edits one pending create card inside a batch and approves its edited arguments", async () => {
    const user = userEvent.setup();
    render(
      <CopilotActions
        workspaceSlug="acme"
        actions={[
          createAction("a1", "First item", "Create First item"),
          createAction("a2", "Second item", "Create Second item"),
        ]}
      />
    );

    // Two pending writes collapse into one batch card.
    expect(screen.getByText("Propose 2 changes")).toBeTruthy();

    // Each row keeps the create form, reachable through its Edit toggle.
    const firstRow = screen.getByText("Create First item").closest("li");
    expect(firstRow).not.toBeNull();
    await user.click(within(firstRow as HTMLElement).getByRole("button", { name: "Edit" }));

    const title = within(firstRow as HTMLElement).getByLabelText("Title");
    await user.clear(title);
    await user.type(title, "Edited title");

    await user.click(screen.getByRole("button", { name: "Approve selected" }));

    expect(copilot.approve).toHaveBeenCalledTimes(2);
    const firstApprove = copilot.approve.mock.calls.find(([_, actionId]) => actionId === "a1");
    expect(firstApprove).toBeDefined();
    const override = firstApprove?.[2] as { items: Array<{ name: string }> } | undefined;
    expect(override?.items.map((item) => item.name)).toEqual(["Edited title"]);
  });
});
