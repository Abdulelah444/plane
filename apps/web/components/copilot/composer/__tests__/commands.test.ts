/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
import { COPILOT_COMMANDS, expandCommand, findCommand } from "../commands";

describe("copilot slash commands", () => {
  it("ships the seven planned commands in order", () => {
    expect(COPILOT_COMMANDS.map((command) => command.trigger)).toEqual([
      "summarize",
      "create",
      "standup",
      "triage",
      "report",
      "find",
      "remember",
    ]);
  });

  it("matches a command by a prefix, case-insensitively", () => {
    expect(findCommand("sum")?.id).toBe("summarize");
    expect(findCommand("SUMMARIZE")?.id).toBe("summarize");
    expect(findCommand("sta")?.id).toBe("standup");
  });

  it("returns nothing for a blank query or an unknown one", () => {
    expect(findCommand("")).toBeUndefined();
    expect(findCommand("  ")).toBeUndefined();
    expect(findCommand("xyz")).toBeUndefined();
  });

  it("expands a command through the supplied translator", () => {
    const summarize = findCommand("summarize");
    // The translator is the seam: expansion is pure and delegates copy to it.
    expect(expandCommand((key) => key, summarize!)).toBe("copilot.composer.commands.summarize.template");

    const english = {
      "copilot.composer.commands.summarize.template": "Summarize the current screen and suggest next steps.",
    };
    expect(expandCommand((key) => english[key as keyof typeof english], summarize!)).toBe(
      "Summarize the current screen and suggest next steps."
    );
  });
});
