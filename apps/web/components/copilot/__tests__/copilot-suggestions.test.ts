/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
import { copilotSuggestions } from "../copilot-suggestions";

describe("copilotSuggestions", () => {
  it("targets an open work item by name", () => {
    const suggestions = copilotSuggestions({ work_item: { id: "i", name: "Fix checkout" } });
    expect(suggestions).toHaveLength(4);
    expect(suggestions[0]).toContain("Fix checkout");
  });

  it("targets an open page by name", () => {
    const suggestions = copilotSuggestions({ page: { id: "p", name: "Launch plan" } });
    expect(suggestions).toHaveLength(4);
    expect(suggestions[0]).toContain("Launch plan");
  });

  it("targets an open module by name", () => {
    const suggestions = copilotSuggestions({ module: { id: "m", name: "Onboarding" } });
    expect(suggestions).toHaveLength(4);
    expect(suggestions[0]).toContain("Onboarding");
  });

  it("favours the work item over the page and module", () => {
    const suggestions = copilotSuggestions({
      work_item: { id: "i", name: "Fix checkout" },
      page: { id: "p", name: "Launch plan" },
      module: { id: "m", name: "Onboarding" },
    });
    expect(suggestions[0]).toContain("Fix checkout");
  });

  it("answers at the project level when no entity is open", () => {
    const suggestions = copilotSuggestions({ project: { id: "prj", name: "Acme" } });
    expect(suggestions).toHaveLength(4);
    expect(suggestions.join(" ")).toContain("Acme");
  });

  it("falls back to generic prompts with no context", () => {
    const suggestions = copilotSuggestions(undefined);
    expect(suggestions).toHaveLength(4);
  });

  it("ignores context entries that carry no name", () => {
    expect(copilotSuggestions({ work_item: { id: "i" } })[0]).not.toContain("undefined");
  });
});
