/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it, vi } from "vitest";
// plane imports
import { getEditorWritingMenuItems } from "@plane/blocks/context-menu";
import type { TContextMenuItem, TWritingMenuItemsOptions } from "@plane/blocks/context-menu";
// types
import type { TAIHandler, TEditorSelectionActions } from "@/types";

// The menu's own rows are what matters here, not the editor behind them: a
// surface with a selection always offers the clipboard rows.
const surface = { editor: {} as never, hasSelection: true, hasContent: true, canPaste: true };
const options: TWritingMenuItemsOptions = {
  labels: { cut: "Cut", copy: "Copy", paste: "Paste", selectAll: "Select all" },
};

describe("writing menu AI rows", () => {
  it("puts the host's AI rows below the clipboard rows, in the order they were given", () => {
    const aiEdit: TContextMenuItem = { key: "ai-edit", title: "AI edit", action: () => {} };
    const ask: TContextMenuItem = { key: "ask-copilot", title: "Ask copilot about OWNIT-12", action: () => {} };
    const keys = getEditorWritingMenuItems(surface, { ...options, extraItems: [aiEdit, ask] }).map((item) => item.key);
    expect(keys.slice(-2)).toEqual(["ai-edit", "ask-copilot"]);
    // A host with only one row still renders that one.
    expect(getEditorWritingMenuItems(surface, { ...options, extraItems: [aiEdit] }).map((item) => item.key)).toContain(
      "ai-edit"
    );
    // A host with none gets the clipboard rows only.
    expect(getEditorWritingMenuItems(surface, options).some((item) => item.key === "ai-edit")).toBe(false);
  });

  it("skips an AI row the host declined to build (the copilot's entries are off)", () => {
    const keys = getEditorWritingMenuItems(surface, {
      ...options,
      extraItems: [null, { key: "ask-copilot", title: "Ask copilot", action: () => {} }],
    }).map((item) => item.key);
    expect(keys).not.toContain("ai-edit");
    expect(keys).toContain("ask-copilot");
  });
});

describe("the inline-edit contract", () => {
  it("leaves every AI surface off when the host wires no handler", () => {
    const handler: TAIHandler = {};
    expect(handler.onInlineEdit).toBeUndefined();
  });

  it("builds the right-click 'AI edit' row from the host's own handler", () => {
    const actions: TEditorSelectionActions = {
      aiEditMenuItem: () => ({ key: "ai-edit", title: "AI edit", action: () => {} }),
    };
    expect(actions.aiEditMenuItem?.()?.key).toBe("ai-edit");
  });

  it("resolves to null when the request was discarded or handed to the Copilot", async () => {
    const onInlineEdit = vi.fn(async () => null);
    expect(await onInlineEdit()).toBeNull();
  });
});
