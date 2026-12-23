/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
// local imports
import { checkPrompt, proposePrompt } from "../selection-prompts";

describe("the prompts a suggestion sends", () => {
  it("a check compares and never changes the document", () => {
    const prompt = checkPrompt("Are the refusals consistent?");

    expect(prompt.startsWith("Are the refusals consistent?")).toBe(true);
    expect(prompt).toContain("report what does not match");
    expect(prompt).toContain("Do not change anything.");
  });

  it("a do proposes a change and waits for approval", () => {
    const prompt = proposePrompt("Create a work item from this row");

    expect(prompt).toContain("Propose this as a change I can approve.");
    expect(prompt).toContain("change nothing until I approve it");
  });
});
