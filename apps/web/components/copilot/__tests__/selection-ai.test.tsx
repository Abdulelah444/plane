/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@plane/i18n", async () => await import("./test-i18n").then((module) => module.default));

// The copilot store the hook reads: the setting and `focus` are all it needs.
const store = vi.hoisted(() => ({
  focus: vi.fn(),
  selectionSuggestionsEnabled: true,
}));

const contextStore = vi.hoisted(() => ({
  textSelection: "" as string,
  setTextSelection: vi.fn((text: string) => {
    contextStore.textSelection = text;
  }),
}));

vi.mock("@/hooks/store/use-copilot", () => ({ useCopilot: () => store }));
vi.mock("@/hooks/store/use-copilot-context", () => ({ useCopilotContextStore: () => contextStore }));

import { useSelectionAI, useSelectionAIMenuItem } from "@/hooks/use-selection-ai";
// local imports
import { checkPrompt, proposePrompt } from "../selection-prompts";

describe("the AI selection dropdown's wiring", () => {
  beforeEach(() => {
    store.focus.mockClear();
    store.selectionSuggestionsEnabled = true;
    contextStore.setTextSelection.mockClear();
    contextStore.textSelection = "";
  });

  it("hands the editor the document it sits in and the person's setting", () => {
    const { result } = renderHook(() =>
      useSelectionAI({
        workspaceSlug: "ws",
        document: {
          type: "work item",
          title: " OWNIT-12 ",
          state: "In Progress",
          surface: "the work item description",
        },
      })
    );

    expect(result.current.documentInfo).toEqual({
      type: "work item",
      title: "OWNIT-12",
      state: "In Progress",
      surface: "the work item description",
    });
    expect(result.current.suggestionsEnabled).toBe(true);
    expect(result.current.port.request).toBeTypeOf("function");
  });

  it("turns the inferred suggestions off with the setting, keeping the port for 'More'", () => {
    store.selectionSuggestionsEnabled = false;
    const { result } = renderHook(() =>
      useSelectionAI({ workspaceSlug: "ws", document: { type: "page", title: "Handbook" } })
    );

    expect(result.current.suggestionsEnabled).toBe(false);
    expect(result.current.port).toBeTruthy();
  });

  it("opens the copilot with the selection as context and the question already asked", () => {
    const { result } = renderHook(() =>
      useSelectionAI({ workspaceSlug: "ws", document: { type: "page", title: "Handbook" } })
    );

    result.current.handlers.onAskCopilot({ text: "seven days", question: "Is that configurable?" });

    expect(contextStore.setTextSelection).toHaveBeenCalledWith("seven days");
    expect(store.focus).toHaveBeenCalledWith("Is that configurable?");
  });

  it("asks a check to compare and change nothing, and a do to propose a change", () => {
    const { result } = renderHook(() =>
      useSelectionAI({ workspaceSlug: "ws", document: { type: "page", title: "Handbook" } })
    );

    result.current.handlers.onCheck({ text: "x", question: "Does T2 match?" });
    expect(store.focus.mock.calls[0][0]).toBe(checkPrompt("Does T2 match?"));
    expect(checkPrompt("q")).toContain("Do not change anything.");

    result.current.handlers.onPropose({ text: "x", action: "create_work_item", instruction: "Create a work item" });
    expect(store.focus.mock.calls[1][0]).toBe(proposePrompt("Create a work item"));
    expect(proposePrompt("q")).toContain("change nothing until I approve it");
  });

  it("prefers the surface's own comment instruction for a 'do' suggestion", () => {
    const { result } = renderHook(() =>
      useSelectionAI({
        workspaceSlug: "ws",
        document: { type: "page", title: "Handbook" },
        writeCommentPrompt: (instruction) => `${instruction} -> a comment`,
      })
    );

    result.current.handlers.onPropose({ text: "x", action: "comment", instruction: "Explain expiry" });

    expect(store.focus).toHaveBeenCalledWith("Explain expiry -> a comment");
  });

  it("offers the right-click AI row only while the dropdown is on", () => {
    const { result: on } = renderHook(() =>
      useSelectionAI({ workspaceSlug: "ws", document: { type: "page", title: "Handbook" } })
    );
    const { result: menuOn } = renderHook(() => useSelectionAIMenuItem(on.current));
    expect(menuOn.current.selectionActions.onAiSelect).toBeTypeOf("function");

    store.selectionSuggestionsEnabled = false;
    const { result: off } = renderHook(() =>
      useSelectionAI({ workspaceSlug: "ws", document: { type: "page", title: "Handbook" } })
    );
    const { result: menuOff } = renderHook(() => useSelectionAIMenuItem(off.current));
    expect(menuOff.current.selectionActions.onAiSelect).toBeUndefined();
  });
});
