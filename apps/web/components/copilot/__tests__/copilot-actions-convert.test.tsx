/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { TCopilotTurn } from "@/store/copilot.store";
import { CopilotActions } from "../copilot-actions";

vi.mock("@plane/i18n", async () => await import("./test-i18n").then((module) => module.default));

const copilot = vi.hoisted(() => ({
  approve: vi.fn(),
  reject: vi.fn(),
  skip: vi.fn(),
  repropose: vi.fn(),
  undo: vi.fn(),
  redo: vi.fn(),
  isApplyingDecision: false,
  alwaysShowDiffs: true,
  editForms: {} as Record<string, { expanded: boolean; draft: Record<string, unknown> }>,
  setEditFormExpanded: vi.fn(),
  setEditFormDraft: vi.fn(),
}));

vi.mock("@/hooks/store/use-copilot", () => ({ useCopilot: () => copilot }));
vi.mock("@/hooks/store/use-project-state", () => ({
  useProjectState: () => ({ fetchProjectStates: vi.fn(), getProjectStates: vi.fn(() => []) }),
}));
vi.mock("@/hooks/store/use-module", () => ({
  useModule: () => ({
    fetchModules: vi.fn(),
    getProjectModuleIds: vi.fn(() => []),
    getModuleNameById: vi.fn((id: string) => id),
  }),
}));

type Action = TCopilotTurn["actions"][number];

const conversionAction = (): Action =>
  ({
    id: "c1",
    tool: "convert_to_template",
    arguments: { project_id: "proj-1", identifier: "TENANCY-4", target_kind: "issue", target_id: "i-1" },
    description: "Convert TENANCY-4 into its template",
    status: "waiting",
    proposed_at: new Date().toISOString(),
    preview_diff: {
      tool: "convert_to_template",
      count: 0,
      items: [
        {
          identifier: "TENANCY-4",
          fields: [
            {
              field: "description",
              before: "Old body text.",
              after: "New body text.",
              is_text: true,
            },
          ],
        },
      ],
      template: "Design Document",
      summary: "Nothing was lost: the old text is kept under “Previous description”.",
      filled: ["Overview", "Goals"],
      partial: [{ key: "needs", heading: "Needs", missing: ["owner", "due date"] }],
      failed: [{ key: "risks", heading: "Risks", error: "The model returned no answer" }],
      kept_from_document: ["Background"],
      open_items: [
        { question: "Who signs off on the budget?", section: "Needs" },
        { question: "Which region ships first?" },
      ],
      preserved: [
        { kind: "image", label: "floor plan" },
        { kind: "mention", label: "@Ada" },
      ],
    },
  }) as Action;

describe("CopilotActions convert_to_template card", () => {
  beforeEach(() => {
    copilot.approve.mockClear();
    copilot.reject.mockClear();
    copilot.isApplyingDecision = false;
    copilot.alwaysShowDiffs = true;
  });

  it("renders filled, partial, failed, preserved and open sections before approval", () => {
    render(<CopilotActions workspaceSlug="acme" actions={[conversionAction()]} />);

    const status = screen.getByTestId("conversion-status");
    const view = within(status);

    // The template and the plain sentence are on top of the breakdown.
    expect(screen.getByText("Template: Design Document")).toBeTruthy();
    expect(view.getByText(/the old text is kept under/)).toBeTruthy();

    // Complete sections are named, with a count.
    expect(view.getByText("2 sections complete")).toBeTruthy();
    expect(view.getByText("Overview")).toBeTruthy();
    expect(view.getByText("Goals")).toBeTruthy();

    // A partly blank section names the values it is missing.
    expect(view.getByText("Partly blank")).toBeTruthy();
    expect(view.getByText("Needs — missing owner, due date")).toBeTruthy();

    // A failed section carries its reason.
    expect(view.getByText("Failed")).toBeTruthy();
    expect(view.getByText("Risks — The model returned no answer")).toBeTruthy();

    // Sections written from the document's own headings, and what is preserved.
    expect(view.getByText(/Background/)).toBeTruthy();
    expect(view.getByText('Preserved under "Previous description"')).toBeTruthy();
    expect(view.getByText("image: floor plan")).toBeTruthy();
    expect(view.getByText("mention: @Ada")).toBeTruthy();

    // The open questions are on the card, with their section when there is one.
    expect(view.getByText("Open questions")).toBeTruthy();
    expect(view.getByText("Who signs off on the budget? (Needs)")).toBeTruthy();
    expect(view.getByText("Which region ships first?")).toBeTruthy();

    // The before/after diff is kept alongside the breakdown.
    const descriptionRow = screen.getByText("description").closest("div");
    expect(descriptionRow).not.toBeNull();
    expect(descriptionRow?.querySelector("ins")).not.toBeNull();
    expect(descriptionRow?.querySelector("del")).not.toBeNull();

    // The raw arguments stay tucked behind the technical-details toggle.
    expect(screen.getByText("Technical details").closest("details")?.open).toBe(false);
  });

  it("keeps the before/after diff when there is no section breakdown", () => {
    const action = conversionAction();
    const diff = action.preview_diff as NonNullable<Action["preview_diff"]>;
    action.preview_diff = {
      ...diff,
      filled: [],
      partial: [],
      failed: [],
      preserved: [],
      open_items: [],
      kept_from_document: [],
    };
    render(<CopilotActions workspaceSlug="acme" actions={[action]} />);

    expect(screen.queryByTestId("conversion-status")).toBeNull();
    expect(screen.getByText("Template: Design Document")).toBeTruthy();
    expect(screen.getByText("description")).toBeTruthy();
  });

  it("still approves the proposal without an override", async () => {
    const user = (await import("@testing-library/user-event")).default.setup();
    render(<CopilotActions workspaceSlug="acme" actions={[conversionAction()]} />);

    await user.click(screen.getByRole("button", { name: "Approve" }));
    expect(copilot.approve).toHaveBeenCalledWith("acme", "c1");
  });
});
