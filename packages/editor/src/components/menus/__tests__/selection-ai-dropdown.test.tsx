/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
// local imports
import type { TSelectionSuggestionRow } from "@/helpers/selection-suggestions";
import { SelectionAIDropdown, orderSelectionSuggestions } from "../bubble-menu/selection-ai-dropdown";

afterEach(() => {
  cleanup();
});

const row = (label: string, kind: TSelectionSuggestionRow["kind"], instant = false): TSelectionSuggestionRow => ({
  id: `${kind}:${label}`,
  kind,
  label,
  instruction: `${label} instruction`,
  instant,
});

const renderDropdown = (props: Partial<Parameters<typeof SelectionAIDropdown>[0]> = {}) => {
  const onAsk = vi.fn();
  const onPick = vi.fn();
  const onLegacyAction = vi.fn();
  const onClose = vi.fn();
  const utils = render(
    <SelectionAIDropdown
      selection="the caller is not an admin"
      location="Requests · R2"
      suggestions={[
        row("Tighten this Refused when for R2", "edit", true),
        row("Does R2 match its row?", "answer", true),
        row("Check this row against Requests", "check"),
      ]}
      onAsk={onAsk}
      onPick={onPick}
      onLegacyAction={onLegacyAction}
      onClose={onClose}
      {...props}
    />
  );
  return { ...utils, onAsk, onPick, onLegacyAction, onClose };
};

describe("the AI dropdown", () => {
  it("shows the ask box, the quoted selection and where it sits", () => {
    renderDropdown();

    expect(screen.getByPlaceholderText("Ask or tell the AI what to do with this...")).toBeTruthy();
    expect(screen.getByTestId("selection-ai-quote").textContent).toContain("the caller is not an admin");
    expect(screen.getByTestId("selection-ai-quote").textContent).toContain("Requests · R2");
  });

  it("lists the instant rows first, each with the icon of its kind", () => {
    renderDropdown();

    const rows = screen.getAllByTestId("selection-ai-suggestion");
    expect(rows.map((element) => element.dataset.instant)).toEqual(["true", "true", "false"]);
    expect(screen.getAllByTestId("selection-ai-kind").map((icon) => icon.getAttribute("aria-label"))).toEqual([
      "Edit",
      "Answer",
      "Check",
    ]);
  });

  it("draws a skeleton row for every inferred row still coming", () => {
    renderDropdown({ suggestions: [row("Tighten this", "edit", true)], isStreaming: true });

    expect(screen.getAllByTestId("selection-ai-skeleton")).toHaveLength(2);
  });

  it("runs the free-text box as an edit and closes", async () => {
    const user = userEvent.setup();
    const { onAsk, onClose } = renderDropdown();

    await user.type(screen.getByTestId("selection-ai-input"), "Make it shorter{Enter}");

    expect(onAsk).toHaveBeenCalledWith("Make it shorter");
    expect(onClose).toHaveBeenCalled();
  });

  it("picks with the arrows and Enter, and closes on Esc", async () => {
    const user = userEvent.setup();
    const { onPick, onClose } = renderDropdown();

    await user.keyboard("{ArrowDown}{ArrowDown}{Enter}");
    expect(onPick).toHaveBeenCalledWith(expect.objectContaining({ label: "Does R2 match its row?" }));

    await user.keyboard("{Escape}");
    expect(onClose).toHaveBeenCalled();
  });

  it("keeps the old fixed actions under a collapsed More", async () => {
    const user = userEvent.setup();
    const { onLegacyAction } = renderDropdown();

    expect(screen.queryByTestId("selection-ai-legacy-shorten")).toBeNull();
    await user.click(screen.getByTestId("selection-ai-more"));
    const shorten = await screen.findByTestId("selection-ai-legacy-shorten");
    await user.click(shorten);

    expect(onLegacyAction).toHaveBeenCalledWith(expect.objectContaining({ task: "shorten" }));
  });

  it("says why the inferred list is empty without hiding the instant rows", () => {
    renderDropdown({
      suggestions: [row("Tighten this", "edit", true)],
      unavailableReason: "No provider is configured.",
    });

    expect(screen.getAllByTestId("selection-ai-suggestion")).toHaveLength(1);
    expect(screen.queryByTestId("selection-ai-empty")).toBeNull();
  });

  it("is a bottom sheet on a phone", () => {
    renderDropdown({ sheet: true });

    expect(screen.getByTestId("selection-ai-dropdown").dataset.sheet).toBe("true");
  });

  it("orders suggestions by kind, the instant ones first", () => {
    const ordered = orderSelectionSuggestions([
      row("do it", "do"),
      row("check it", "check"),
      row("answer it", "answer", true),
      row("edit it", "edit", true),
    ]);

    expect(ordered.map((suggestion) => suggestion.label)).toEqual(["edit it", "answer it", "check it", "do it"]);
  });
});
