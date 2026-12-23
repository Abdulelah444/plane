/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { TCopilotTurn } from "@/store/copilot.store";
import { CopilotActions } from "../copilot-actions";

vi.mock("@plane/i18n", async () => await import("./test-i18n").then((module) => module.default));

// The batch card reads `approve`, `reject`, `skip`, `repropose`, `undo`,
// `redo` and `isApplyingDecision` from the copilot store; the create-work-items
// form reads the project-state and module stores for its dropdowns. The edit
// forms now also read/write per-proposal edit-form state (`editForms`), so the
// mock keeps a small real object behind those calls to exercise the re-seeding.
const copilot = vi.hoisted(() => {
  const editForms: Record<string, { expanded: boolean; draft: Record<string, unknown> }> = {};
  return {
    approve: vi.fn(),
    reject: vi.fn(),
    skip: vi.fn(),
    repropose: vi.fn(),
    undo: vi.fn(),
    redo: vi.fn(),
    isApplyingDecision: false,
    alwaysShowDiffs: true,
    editForms,
    setEditFormExpanded: (id: string, expanded: boolean) => {
      const entry = (editForms[id] ??= { expanded: false, draft: {} });
      entry.expanded = expanded;
    },
    setEditFormDraft: (id: string, draft: Record<string, unknown>) => {
      const entry = (editForms[id] ??= { expanded: false, draft: {} });
      entry.draft = draft;
    },
  };
});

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
    copilot.isApplyingDecision = false;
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

const simpleAction = (overrides: Partial<Action> = {}): Action =>
  ({
    id: "s1",
    tool: "add_work_item_comment",
    arguments: { comment: "hello" },
    description: "Add a comment",
    status: "waiting",
    proposed_at: new Date().toISOString(),
    ...overrides,
  }) as Action;

const expiredAction = (overrides: Partial<Action> = {}): Action =>
  ({
    id: "e1",
    tool: "create_work_item",
    arguments: { name: "X" },
    description: "Create X",
    status: "expired",
    ...overrides,
  }) as Action;

describe("CopilotActions pending cards", () => {
  beforeEach(() => {
    copilot.approve.mockClear();
    copilot.reject.mockClear();
    copilot.skip.mockClear();
    copilot.repropose.mockClear();
    copilot.isApplyingDecision = false;
  });

  it("approves a simple pending card", async () => {
    const user = userEvent.setup();
    render(<CopilotActions workspaceSlug="acme" actions={[simpleAction()]} />);

    await user.click(screen.getByRole("button", { name: "Approve" }));
    expect(copilot.approve).toHaveBeenCalledTimes(1);
    expect(copilot.approve.mock.calls[0].slice(0, 2)).toEqual(["acme", "s1"]);
  });

  it("rejects a pending card, forwarding an optional note", async () => {
    const user = userEvent.setup();
    render(<CopilotActions workspaceSlug="acme" actions={[simpleAction()]} />);

    await user.click(screen.getByRole("button", { name: "Reject" }));
    await user.type(screen.getByLabelText("Rejection note"), "not now");
    await user.click(screen.getByRole("button", { name: "Confirm" }));

    expect(copilot.reject).toHaveBeenCalledWith("acme", "s1", "not now");
  });

  it("re-proposes an expired card", async () => {
    const user = userEvent.setup();
    render(<CopilotActions workspaceSlug="acme" actions={[expiredAction()]} />);

    await user.click(screen.getByRole("button", { name: "Re-propose" }));
    expect(copilot.repropose).toHaveBeenCalledWith("acme", "e1");
  });

  it("disables the approve and reject buttons while a decision is applying", async () => {
    copilot.isApplyingDecision = true;
    const user = userEvent.setup();
    render(<CopilotActions workspaceSlug="acme" actions={[simpleAction()]} />);

    const approve = screen.getByRole("button", { name: "Approve" }) as HTMLButtonElement;
    const reject = screen.getByRole("button", { name: "Reject" }) as HTMLButtonElement;
    expect(approve.disabled).toBe(true);
    expect(reject.disabled).toBe(true);

    // A disabled button cannot settle another card mid-continuation.
    await user.click(approve);
    expect(copilot.approve).not.toHaveBeenCalled();
  });
});

const updateAction = (overrides: Partial<Action> = {}): Action =>
  ({
    id: "u1",
    tool: "update_work_item",
    arguments: { project_id: "proj-1", identifier: "CAP-1", priority: "high" },
    description: "Update CAP-1 (priority)",
    status: "waiting",
    proposed_at: new Date().toISOString(),
    ...overrides,
  }) as Action;

describe("CopilotActions preview diff", () => {
  beforeEach(() => {
    copilot.approve.mockClear();
    copilot.reject.mockClear();
    copilot.isApplyingDecision = false;
    copilot.alwaysShowDiffs = true;
  });

  it("renders a readable diff for a single update instead of raw JSON", () => {
    render(
      <CopilotActions
        workspaceSlug="acme"
        actions={[
          updateAction({
            preview_diff: {
              tool: "update_work_item",
              items: [
                {
                  identifier: "CAP-1",
                  fields: [{ field: "priority", before: "medium", after: "high" }],
                },
              ],
              count: 1,
            },
          }),
        ]}
      />
    );

    // The names "medium" and "high" appear, and the raw JSON is tucked away.
    expect(screen.getByText("→ high")).toBeTruthy();
    expect(screen.getByText("medium")).toBeTruthy();
    expect(screen.queryByText('"priority"')).toBeNull();
  });

  it("tucks raw arguments behind the technical-details toggle", async () => {
    const user = userEvent.setup();
    render(
      <CopilotActions
        workspaceSlug="acme"
        actions={[
          updateAction({
            preview_diff: {
              tool: "update_work_item",
              items: [{ identifier: "CAP-1", fields: [{ field: "priority", before: "medium", after: "high" }] }],
              count: 1,
            },
          }),
        ]}
      />
    );

    await user.click(screen.getByText("Technical details"));
    // The raw JSON surface becomes visible once expanded.
    expect(screen.getByText(/"priority"/)).toBeTruthy();
  });

  it("collapses a bulk diff past ten items with a show-all control", async () => {
    const user = userEvent.setup();
    const items = Array.from({ length: 12 }, (_, index) => ({
      identifier: `CAP-${index + 1}`,
      fields: [{ field: "priority", before: "medium", after: "high" }],
    }));
    render(
      <CopilotActions
        workspaceSlug="acme"
        actions={[
          updateAction({
            tool: "update_work_items",
            arguments: { project_id: "proj-1", priority: "high" },
            preview_diff: { tool: "update_work_items", items, count: 12 },
          }),
        ]}
      />
    );

    // Only the first ten identifiers render until the user asks for more.
    expect(screen.getByText("CAP-1")).toBeTruthy();
    expect(screen.queryByText("CAP-12")).toBeNull();
    const showAll = screen.getByText("Show all 12 items");
    await user.click(showAll);
    expect(screen.getByText("CAP-12")).toBeTruthy();
  });

  it("renders a bulk template row as prose, not as an inline field", () => {
    render(
      <CopilotActions
        workspaceSlug="acme"
        actions={[
          updateAction({
            tool: "apply_template_to_many",
            arguments: { project_id: "proj-1", template_id: "tpl-1" },
            preview_diff: {
              tool: "apply_template_to_many",
              items: [
                {
                  identifier: "TENANCY-4",
                  fields: [
                    {
                      field: "description",
                      before: "Existing text.",
                      after: "Existing text. Needs Notes",
                      is_text: true,
                    },
                  ],
                },
              ],
              count: 1,
              template: "Design Document",
              sections: ["Needs", "Notes"],
            },
          }),
        ]}
      />
    );

    // The document is named, and its prose diff renders through the word-diff row:
    // only what is added is marked, so the unchanged text is not repeated.
    expect(screen.getByText("TENANCY-4")).toBeTruthy();
    expect(screen.getByText("description")).toBeTruthy();
    expect(screen.getByText("NeedsNotes")).toBeTruthy();
    // It never falls back to the one-line "field: before → after" form.
    expect(screen.queryByText(/→ Existing text/)).toBeNull();
  });

  it("hides the diff entirely when the user turned diffs off", () => {
    copilot.alwaysShowDiffs = false;
    render(
      <CopilotActions
        workspaceSlug="acme"
        actions={[
          updateAction({
            preview_diff: {
              tool: "update_work_item",
              items: [{ identifier: "CAP-1", fields: [{ field: "priority", before: "medium", after: "high" }] }],
              count: 1,
            },
          }),
        ]}
      />
    );

    expect(screen.queryByText("→ high")).toBeNull();
  });
});

const restoreAction = (overrides: Partial<Action> = {}): Action =>
  ({
    id: "r1",
    tool: "restore_work_item_description",
    arguments: { project_id: "proj-1", identifier: "CAP-1", version_id: "v1" },
    description: "Restore CAP-1 to description version v1 (overwrites the current description)",
    status: "waiting",
    proposed_at: new Date().toISOString(),
    preview_diff: {
      tool: "restore_work_item_description",
      items: [
        {
          identifier: "CAP-1",
          fields: [
            {
              field: "description",
              before: "The body as it is now.",
              after: "The body as it was.",
              is_text: true,
            },
            { field: "restoring from", before: "", after: "version saved 2026-01-04T09:00:00+00:00" },
            { field: "saved by", before: "", after: "Ada Lovelace" },
            { field: "current description", before: "", after: "saved as a new version first" },
          ],
        },
      ],
      count: 1,
    },
    ...overrides,
  }) as Action;

describe("CopilotActions description revert", () => {
  beforeEach(() => {
    copilot.approve.mockClear();
    copilot.reject.mockClear();
    copilot.isApplyingDecision = false;
    copilot.alwaysShowDiffs = true;
  });

  it("shows the before/after text diff instead of raw JSON", () => {
    render(<CopilotActions workspaceSlug="acme" actions={[restoreAction()]} />);

    // The prose renders through the word diff: only what changes is marked —
    // the words going away and the words coming back — so the unchanged text is
    // never repeated as "before → after".
    expect(screen.getByText("isnow.")).toBeTruthy();
    expect(screen.getByText("was.")).toBeTruthy();
    expect(screen.queryByText(/→ The body as it was\./)).toBeNull();
    // Where the version came from and the safety promise are on the card.
    expect(screen.getByText(/version saved 2026-01-04T09:00:00\+00:00/)).toBeTruthy();
    expect(screen.getByText(/Ada Lovelace/)).toBeTruthy();
    expect(screen.getByText(/saved as a new version first/)).toBeTruthy();
    // It is not the raw arguments dump.
    expect(screen.queryByText(/"version_id"/)).toBeNull();
  });

  it("keeps the destructive warning and approves without an override", async () => {
    const user = userEvent.setup();
    render(<CopilotActions workspaceSlug="acme" actions={[restoreAction()]} />);

    expect(screen.getByText("⚠")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Approve anyway" }));

    // A revert names one version; there is nothing to edit, so no override is sent.
    expect(copilot.approve).toHaveBeenCalledWith("acme", "r1");
  });

  it("falls back to the plain card when the server sent no preview", () => {
    render(
      <CopilotActions workspaceSlug="acme" actions={[restoreAction({ preview_diff: undefined } as Partial<Action>)]} />
    );

    // No diff to show, but the description and Approve are still there.
    expect(screen.getByText(/Restore CAP-1 to description version v1/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Approve anyway" })).toBeTruthy();
  });
});

const batchUpdateAction = (id: string, description: string, priority = "high"): Action =>
  ({
    id,
    tool: "update_work_items",
    arguments: { project_id: "proj-1", priority },
    description,
    status: "waiting",
    editable_fields: ["priority", "state_id", "start_date", "target_date"],
  }) as Action;

describe("CopilotActions keeps each card's edit form", () => {
  beforeEach(() => {
    copilot.approve.mockClear();
    copilot.reject.mockClear();
    copilot.skip.mockClear();
    copilot.isApplyingDecision = false;
    copilot.alwaysShowDiffs = true;
    for (const key of Object.keys(copilot.editForms)) delete copilot.editForms[key];
  });

  it("keeps edits when a single pending card grows into a batch", async () => {
    const user = userEvent.setup();
    const { rerender } = render(
      <CopilotActions workspaceSlug="acme" actions={[batchUpdateAction("b1", "Update A")]} />
    );

    // A single pending card shows its edit form directly (no Edit toggle).
    await user.selectOptions(screen.getByLabelText("Priority"), "urgent");

    // A second pending write turns the single card into a batch.
    rerender(
      <CopilotActions
        workspaceSlug="acme"
        actions={[batchUpdateAction("b1", "Update A"), batchUpdateAction("b2", "Update B")]}
      />
    );

    const row = screen.getByText("Update A").closest("li") as HTMLElement;
    await user.click(within(row).getByRole("button", { name: "Edit" }));
    expect((within(row).getByLabelText("Priority") as HTMLSelectElement).value).toBe("urgent");
  });

  it("keeps every form's values and open state when another card joins the batch", async () => {
    const user = userEvent.setup();
    const { rerender } = render(
      <CopilotActions
        workspaceSlug="acme"
        actions={[batchUpdateAction("b1", "Update A"), batchUpdateAction("b2", "Update B")]}
      />
    );

    const firstRow = screen.getByText("Update A").closest("li") as HTMLElement;
    await user.click(within(firstRow).getByRole("button", { name: "Edit" }));
    await user.selectOptions(within(firstRow).getByLabelText("Priority"), "urgent");
    fireEvent.change(within(firstRow).getByLabelText("Start date"), { target: { value: "2026-01-02" } });

    const secondRow = screen.getByText("Update B").closest("li") as HTMLElement;
    await user.click(within(secondRow).getByRole("button", { name: "Edit" }));
    await user.selectOptions(within(secondRow).getByLabelText("Priority"), "low");

    rerender(
      <CopilotActions
        workspaceSlug="acme"
        actions={[
          batchUpdateAction("b1", "Update A"),
          batchUpdateAction("b2", "Update B"),
          batchUpdateAction("b3", "Update C"),
        ]}
      />
    );

    const firstAfter = screen.getByText("Update A").closest("li") as HTMLElement;
    expect(within(firstAfter).getByRole("button", { name: "Hide" })).toBeTruthy();
    expect((within(firstAfter).getByLabelText("Priority") as HTMLSelectElement).value).toBe("urgent");
    expect((within(firstAfter).getByLabelText("Start date") as HTMLInputElement).value).toBe("2026-01-02");

    const secondAfter = screen.getByText("Update B").closest("li") as HTMLElement;
    expect(within(secondAfter).getByRole("button", { name: "Hide" })).toBeTruthy();
    expect((within(secondAfter).getByLabelText("Priority") as HTMLSelectElement).value).toBe("low");
  });
});
