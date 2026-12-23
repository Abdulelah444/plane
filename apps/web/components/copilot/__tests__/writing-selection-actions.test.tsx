/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { render } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

// The store the inline hooks read: only the switch and `focus` matter here.
const store = vi.hoisted(() => ({
  focus: vi.fn(),
  surfaces: { inlineEntries: true },
}));

const contextStore = vi.hoisted(() => ({
  textSelection: "",
  setTextSelection: vi.fn((text: string) => {
    contextStore.textSelection = text;
  }),
  payload: { screen: [{ type: "work_item", id: "1", title: "Renew the lease", summary: { identifier: "OWNIT-12" } }] },
}));

vi.mock("@/hooks/store/use-copilot", () => ({ useCopilot: () => store }));
vi.mock("@/hooks/store/use-copilot-context", () => ({ useCopilotContextStore: () => contextStore }));

import { useWritingSelectionActions } from "../writing-selection-actions";

type TActions = ReturnType<typeof useWritingSelectionActions>;

/** Render the hook and hand its row back to the test. */
function useProbe() {
  return useWritingSelectionActions();
}

describe("useWritingSelectionActions", () => {
  beforeEach(() => {
    store.surfaces.inlineEntries = true;
    store.focus.mockClear();
    contextStore.setTextSelection.mockClear();
    contextStore.textSelection = "";
  });

  it("offers the same copilot row row menus get, named after the entity on screen", () => {
    let actions: TActions | undefined;
    const Probe = () => {
      actions = useProbe();
      return null;
    };
    render(<Probe />);
    expect(actions?.askCopilotMenuItem?.()?.title).toBe("Ask copilot about OWNIT-12");
  });

  it("opens the copilot about the text that was selected", () => {
    contextStore.textSelection = "the lease runs out in March";
    let actions: TActions | undefined;
    const Probe = () => {
      actions = useProbe();
      return null;
    };
    render(<Probe />);

    actions?.askCopilotMenuItem?.()?.action();

    expect(store.focus).toHaveBeenCalledTimes(1);
    expect(contextStore.textSelection).toBe("the lease runs out in March");
  });

  it("offers no row when the copilot's inline entry points are switched off", () => {
    store.surfaces.inlineEntries = false;
    let actions: TActions | undefined;
    const Probe = () => {
      actions = useProbe();
      return null;
    };
    render(<Probe />);
    expect(actions?.askCopilotMenuItem?.()).toBeNull();
  });
});
