/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

vi.mock("@plane/i18n", async () => await import("../../__tests__/test-i18n").then((module) => module.default));

import { MentionPicker } from "../mention-picker";
import type { TCopilotMention } from "../mentions";

const items: TCopilotMention[] = [
  { kind: "work_item", id: "wi-1", title: "Login", label: "OWNIT-12" },
  { kind: "work_item", id: "wi-2", title: "Signup", label: "OWNIT-13" },
  { kind: "page", id: "pg-1", title: "API spec" },
  { kind: "member", id: "u-1", title: "Ada Lovelace" },
];

describe("MentionPicker", () => {
  it("groups items by kind and renders each with its label", () => {
    const onSelect = vi.fn();
    render(<MentionPicker items={items} active={0} onSelect={onSelect} onHover={vi.fn()} />);

    // One group heading per kind present.
    expect(screen.getByText("Work items")).toBeTruthy();
    expect(screen.getByText("Pages")).toBeTruthy();
    expect(screen.getByText("People")).toBeTruthy();

    const options = screen.getAllByTestId("copilot-mention-option");
    expect(options).toHaveLength(4);
    expect(options[0].textContent).toContain("Login");
    expect(options[0].textContent).toContain("OWNIT-12");
  });

  it("highlights the active option and selects on click", async () => {
    const user = userEvent.setup();
    const onSelect = vi.fn();
    render(<MentionPicker items={items} active={1} onSelect={onSelect} onHover={vi.fn()} />);

    const options = screen.getAllByTestId("copilot-mention-option");
    expect(options[1].getAttribute("aria-selected")).toBe("true");
    expect(options[0].getAttribute("aria-selected")).toBe("false");

    await user.click(options[0]);
    expect(onSelect).toHaveBeenCalledWith(items[0]);
  });

  it("reports hover so the composer can move the highlight", async () => {
    const user = userEvent.setup();
    const onHover = vi.fn();
    render(<MentionPicker items={items} active={0} onSelect={vi.fn()} onHover={onHover} />);

    await user.hover(screen.getAllByTestId("copilot-mention-option")[2]);
    expect(onHover).toHaveBeenCalledWith(2);
  });

  it("shows a no-matches state for an empty list", () => {
    render(<MentionPicker items={[]} active={0} onSelect={vi.fn()} onHover={vi.fn()} />);
    expect(screen.getByTestId("copilot-mention-empty").textContent).toBe("No matches");
  });
});
