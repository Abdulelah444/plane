/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
import { copilotSuggestions } from "../copilot-suggestions";

const screenItem = (type: string, title: string) => ({
  type: type as never,
  id: "id",
  title,
  summary: {},
});

describe("copilotSuggestions", () => {
  it("targets an open work item by name", () => {
    const suggestions = copilotSuggestions({ screen: [screenItem("work_item", "Fix checkout")] });
    expect(suggestions).toHaveLength(4);
    expect(suggestions[0]).toContain("Fix checkout");
  });

  it("targets an open page by name", () => {
    const suggestions = copilotSuggestions({ screen: [screenItem("page", "Launch plan")] });
    expect(suggestions).toHaveLength(4);
    expect(suggestions[0]).toContain("Launch plan");
  });

  it("targets an open module by name", () => {
    const suggestions = copilotSuggestions({ screen: [screenItem("module", "Onboarding")] });
    expect(suggestions).toHaveLength(5);
    expect(suggestions[0]).toContain("Onboarding");
  });

  it("follows a board list with board-specific prompts", () => {
    const suggestions = copilotSuggestions({
      screen: [{ type: "list" as never, id: "b", title: "Ownit", summary: { layout: "kanban" } }],
    });
    expect(suggestions[0]).toBe("What is overdue here?");
  });

  it("favours the work item over the page and module", () => {
    const suggestions = copilotSuggestions({
      screen: [
        screenItem("page", "Launch plan"),
        screenItem("work_item", "Fix checkout"),
        screenItem("module", "Onboarding"),
      ],
    });
    expect(suggestions[0]).toContain("Fix checkout");
  });

  it("answers at the project level when no entity is open", () => {
    const suggestions = copilotSuggestions({ screen: [screenItem("project", "Acme")] });
    expect(suggestions).toHaveLength(4);
    expect(suggestions.join(" ")).toContain("Acme");
  });

  it("falls back to generic prompts with no context", () => {
    const suggestions = copilotSuggestions(undefined);
    expect(suggestions).toHaveLength(4);
  });

  it("ignores context entries that carry no name", () => {
    const noName = { type: "work_item" as never, id: "i", title: "", summary: {} };
    expect(copilotSuggestions({ screen: [noName] })[0]).not.toContain("undefined");
  });
});
