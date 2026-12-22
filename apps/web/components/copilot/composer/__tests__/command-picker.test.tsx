/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

vi.mock("@plane/i18n", async () => await import("../../__tests__/test-i18n").then((module) => module.default));

import { COPILOT_COMMANDS } from "../commands";
import { CommandPicker } from "../command-picker";

describe("CommandPicker", () => {
  it("renders every command with its trigger and description", () => {
    render(<CommandPicker commands={COPILOT_COMMANDS} active={0} onSelect={vi.fn()} onHover={vi.fn()} />);

    const options = screen.getAllByTestId("copilot-command-option");
    expect(options).toHaveLength(7);
    expect(screen.getByText("/summarize")).toBeTruthy();
    expect(screen.getByText("Summarize the current screen")).toBeTruthy();
  });

  it("highlights the active command and selects on click", async () => {
    const user = userEvent.setup();
    const onSelect = vi.fn();
    render(<CommandPicker commands={COPILOT_COMMANDS} active={1} onSelect={onSelect} onHover={vi.fn()} />);

    const options = screen.getAllByTestId("copilot-command-option");
    expect(options[1].getAttribute("aria-selected")).toBe("true");

    await user.click(options[2]);
    expect(onSelect).toHaveBeenCalledWith(COPILOT_COMMANDS[2]);
  });

  it("shows a no-matches state for an empty list", () => {
    render(<CommandPicker commands={[]} active={0} onSelect={vi.fn()} onHover={vi.fn()} />);
    expect(screen.getByTestId("copilot-command-empty").textContent).toBe("No matches");
  });
});
