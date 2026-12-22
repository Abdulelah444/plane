/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
import { copilotFollowUps, MAX_FOLLOW_UPS, type TCopilotSuggestionInput } from "../copilot-follow-ups";
import { t } from "./test-i18n";

const base = (overrides: Partial<TCopilotSuggestionInput> = {}): TCopilotSuggestionInput => ({
  content: "Here are the open items.",
  toolResults: [],
  proposedTools: [],
  ...overrides,
});

describe("copilotFollowUps", () => {
  it("always offers two or three prompts, never one", () => {
    const inputs: TCopilotSuggestionInput[] = [
      base(),
      base({ toolResults: [{ tool: "list_work_items", result: { issues: [1, 2] } }] }),
      base({ proposedTools: ["create_work_items"] }),
      base({ content: "Should I continue?" }),
      base({ contextLabel: "OWNIT-12" }),
    ];
    for (const input of inputs) {
      const suggestions = copilotFollowUps(t, input);
      expect(suggestions.length).toBeGreaterThanOrEqual(2);
      expect(suggestions.length).toBeLessThanOrEqual(MAX_FOLLOW_UPS);
      // Distinct chips only: a repeated prompt is a dead button.
      expect(new Set(suggestions).size).toBe(suggestions.length);
    }
  });

  it("reads what tools ran: rows found invites digging in, not searching again", () => {
    const suggestions = copilotFollowUps(
      t,
      base({ toolResults: [{ tool: "search_work_items", result: { issues: [{ id: "1" }] } }] })
    );
    expect(suggestions[0]).toBe("Show the key details of what you found");
    expect(suggestions).toContain("Narrow that down by priority");
  });

  it("treats an empty lookup as a miss and does not claim there are details", () => {
    const suggestions = copilotFollowUps(
      t,
      base({ toolResults: [{ tool: "search_work_items", result: { issues: [] } }] })
    );
    expect(suggestions).not.toContain("Show the key details of what you found");
  });

  it("a proposal invites approval follow-ups", () => {
    const suggestions = copilotFollowUps(t, base({ proposedTools: ["create_work_items"] }));
    expect(suggestions[0]).toBe("Did every change apply, and what is left?");
  });

  it("answers a question the copilot asked back", () => {
    const suggestions = copilotFollowUps(
      t,
      base({ content: "I can create three items. Should I go ahead?", proposedTools: ["create_work_items"] })
    );
    expect(suggestions).toContain("Answer your question: yes, go ahead");
  });

  it("uses the open item's name when the turn ran against one", () => {
    const suggestions = copilotFollowUps(
      t,
      base({ toolResults: [{ tool: "get_work_item", result: { id: "x" } }], contextLabel: "OWNIT-12" })
    );
    expect(suggestions.join(" ")).toContain("OWNIT-12");
  });

  it("a plain statement with no tools still offers generic next steps", () => {
    const suggestions = copilotFollowUps(t, base({ content: "I can help with work items, pages and modules." }));
    expect(suggestions).toContain("Turn that into work items");
  });
});
