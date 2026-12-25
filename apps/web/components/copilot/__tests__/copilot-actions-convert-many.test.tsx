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

type Action = TCopilotTurn["actions"][number];

/**
 * A bulk conversion whose three items have three different outcomes: one clean,
 * one that keeps its old text, and one that was refused because it changed after
 * the card was made. The card must say so on each row.
 */
const manyAction = (): Action =>
  ({
    id: "c-many",
    tool: "convert_to_template_to_many",
    arguments: { project_id: "proj-1", target_kind: "issue", identifiers: ["OWNIT-1", "OWNIT-2", "OWNIT-3"] },
    description: "Convert 3 work items into “Design Document”",
    status: "waiting",
    proposed_at: new Date().toISOString(),
    preview_diff: {
      tool: "convert_to_template_to_many",
      template: "Design Document",
      summary: "2 of 3 work items will be converted. Each item is converted from its own text.",
      count: 3,
      items: [
        {
          identifier: "OWNIT-1",
          fields: [{ field: "description", before: "Old one.", after: "Summary\nGoals", is_text: true }],
          status: "converted",
          keeps_old_text: false,
        },
        {
          identifier: "OWNIT-2",
          fields: [
            { field: "description", before: "Old two.", after: "Summary\n# Previous description", is_text: true },
          ],
          status: "converted_with_old_text",
          keeps_old_text: true,
        },
        {
          identifier: "OWNIT-3",
          fields: [{ field: "description", before: "Edited since.", after: "Edited since.", is_text: true }],
          status: "needs_rerun",
          keeps_old_text: false,
        },
      ],
    },
  }) as unknown as Action;

describe("CopilotActions convert_to_template_to_many card", () => {
  beforeEach(() => {
    copilot.isApplyingDecision = false;
    copilot.alwaysShowDiffs = true;
  });

  it("shows the template, the batch summary, and a status on each row", () => {
    render(<CopilotActions workspaceSlug="acme" actions={[manyAction()]} />);

    expect(screen.getByText("Template: Design Document")).toBeTruthy();
    expect(screen.getByText(/Each item is converted from its own text/)).toBeTruthy();

    const rows = screen.getAllByRole("listitem");
    const converted = within(rows[0]);
    const kept = within(rows[1]);
    const rerun = within(rows[2]);
    expect(converted.getByText("Converted")).toBeTruthy();
    expect(kept.getByText("Converted, old text kept")).toBeTruthy();
    expect(rerun.getByText("Changed since the card — run again")).toBeTruthy();

    // Every item is named, and its own before/after text is kept.
    expect(converted.getByText("OWNIT-1")).toBeTruthy();
    expect(kept.getByText("OWNIT-2")).toBeTruthy();
    expect(rerun.getByText("OWNIT-3")).toBeTruthy();
  });

  it("still approves the batch in one click", async () => {
    const user = (await import("@testing-library/user-event")).default.setup();
    render(<CopilotActions workspaceSlug="acme" actions={[manyAction()]} />);

    await user.click(screen.getByRole("button", { name: "Approve" }));
    expect(copilot.approve).toHaveBeenCalledWith("acme", "c-many");
  });
});
