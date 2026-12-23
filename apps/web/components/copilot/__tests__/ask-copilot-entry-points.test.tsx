/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@plane/i18n", async () => await import("./test-i18n").then((module) => module.default));

// The store the inline hooks read: only the switch and `focus` matter here.
const store = vi.hoisted(() => ({
  focus: vi.fn(),
  surfaces: { inlineEntries: true },
}));

const contextStore = vi.hoisted(() => {
  const liveItems: Record<string, unknown> = {};
  return {
    liveItems,
    textSelection: "" as string,
    setTextSelection: vi.fn((text: string) => {
      contextStore.textSelection = text;
    }),
    get payload() {
      return { screen: Object.values(liveItems) };
    },
  };
});

vi.mock("@/hooks/store/use-copilot", () => ({ useCopilot: () => store }));
vi.mock("@/hooks/store/use-copilot-context", () => ({ useCopilotContextStore: () => contextStore }));

import { AskCopilotButton } from "../ask-copilot-button";
import { useAskCopilotSelectionAction } from "../ask-copilot-selection";
import { useAskCopilotMenuItem } from "../ask-copilot-menu-item";
import { usePowerKAskCopilotCommand } from "../power-k-ask-copilot";
import { copilotTargetFrom, useCopilotInlineTarget } from "../use-copilot-inline";

/** Render a hook result into the DOM so the test can click what a user would. */
function HookProbe({ renderContent }: { renderContent: () => React.ReactNode }) {
  return <>{renderContent()}</>;
}

const registerWorkItem = () => {
  contextStore.liveItems["work_item:1"] = {
    type: "work_item",
    id: "1",
    title: "Renew the lease",
    summary: { identifier: "OWNIT-12" },
  };
};

describe("copilotTargetFrom", () => {
  it("names the most specific layer by its identifier", () => {
    expect(
      copilotTargetFrom({
        screen: [{ type: "work_item", id: "1", title: "Renew", summary: { identifier: "OWNIT-12" } }],
      })
    ).toEqual({ type: "work_item", title: "Renew", label: "OWNIT-12" });
  });

  it("falls back to the title when there is no identifier", () => {
    expect(copilotTargetFrom({ screen: [{ type: "page", id: "p", title: "Handbook", summary: {} }] })).toEqual({
      type: "page",
      title: "Handbook",
      label: "Handbook",
    });
  });

  it("is undefined when nothing is on screen", () => {
    expect(copilotTargetFrom({ screen: [] })).toBeUndefined();
    expect(copilotTargetFrom({})).toBeUndefined();
  });
});

describe("AskCopilotButton", () => {
  beforeEach(() => {
    store.surfaces.inlineEntries = true;
    store.focus.mockClear();
  });

  it("opens the copilot with the suggested prompt", async () => {
    const user = userEvent.setup();
    render(<AskCopilotButton suggestedPrompt="Summarize OWNIT-12" />);

    await user.click(screen.getByRole("button", { name: "Ask copilot about this" }));

    expect(store.focus).toHaveBeenCalledWith("Summarize OWNIT-12");
  });

  it("renders nothing when the inline entry points are switched off", () => {
    store.surfaces.inlineEntries = false;
    render(<AskCopilotButton suggestedPrompt="Summarize OWNIT-12" />);

    expect(screen.queryByRole("button", { name: "Ask copilot about this" })).toBeNull();
  });
});

describe("useCopilotInlineTarget", () => {
  beforeEach(() => {
    store.surfaces.inlineEntries = true;
    for (const key of Object.keys(contextStore.liveItems)) delete contextStore.liveItems[key];
  });

  it("returns the live screen target when entries are on", () => {
    registerWorkItem();
    let target: ReturnType<typeof useCopilotInlineTarget> | undefined;
    const Probe = () => {
      target = useCopilotInlineTarget();
      return null;
    };
    render(<HookProbe renderContent={() => <Probe />} />);
    expect(target?.label).toBe("OWNIT-12");
  });

  it("returns nothing when entries are off, so every caller hides at once", () => {
    registerWorkItem();
    store.surfaces.inlineEntries = false;
    let target: ReturnType<typeof useCopilotInlineTarget> | undefined;
    const Probe = () => {
      target = useCopilotInlineTarget();
      return null;
    };
    render(<HookProbe renderContent={() => <Probe />} />);
    expect(target).toBeUndefined();
  });
});

describe("useAskCopilotMenuItem", () => {
  beforeEach(() => {
    store.surfaces.inlineEntries = true;
    store.focus.mockClear();
    for (const key of Object.keys(contextStore.liveItems)) delete contextStore.liveItems[key];
  });

  it("names the entity on screen and opens the copilot about it", async () => {
    registerWorkItem();
    const user = userEvent.setup();
    const Probe = () => {
      const item = useAskCopilotMenuItem();
      return item ? <button onClick={() => item.action()}>{item.title}</button> : <span>no row</span>;
    };
    render(<HookProbe renderContent={() => <Probe />} />);

    await user.click(screen.getByRole("button", { name: "Ask copilot about OWNIT-12" }));

    expect(store.focus).toHaveBeenCalledTimes(1);
    // The prompt is the work-item ask, named after the identifier.
    expect(String(store.focus.mock.calls[0][0])).toContain("OWNIT-12");
  });

  it("uses a live target the caller names, even when a broader layer is on screen", async () => {
    contextStore.liveItems["list:1"] = { type: "list", id: "1", title: "Work items", summary: {} };
    const user = userEvent.setup();
    const Probe = () => {
      const item = useAskCopilotMenuItem(undefined, { type: "work_item", title: "Row", label: "OWNIT-99" });
      return item ? <button onClick={() => item.action()}>{item.title}</button> : <span>no row</span>;
    };
    render(<HookProbe renderContent={() => <Probe />} />);

    await user.click(screen.getByRole("button", { name: "Ask copilot about OWNIT-99" }));

    expect(String(store.focus.mock.calls[0][0])).toContain("OWNIT-99");
  });

  it("adds no row when the inline entry points are switched off", () => {
    registerWorkItem();
    store.surfaces.inlineEntries = false;
    let hasRow = true;
    const Probe = () => {
      hasRow = useAskCopilotMenuItem() !== null;
      return null;
    };
    render(<HookProbe renderContent={() => <Probe />} />);
    expect(hasRow).toBe(false);
  });

  it("adds no row when nothing is on screen to name", () => {
    let hasRow = true;
    const Probe = () => {
      hasRow = useAskCopilotMenuItem() !== null;
      return null;
    };
    render(<HookProbe renderContent={() => <Probe />} />);
    expect(hasRow).toBe(false);
  });
});

describe("usePowerKAskCopilotCommand", () => {
  beforeEach(() => {
    store.surfaces.inlineEntries = true;
    store.focus.mockClear();
    for (const key of Object.keys(contextStore.liveItems)) delete contextStore.liveItems[key];
  });

  it("offers one command for the entity the palette is on, and it opens the copilot", async () => {
    const user = userEvent.setup();
    let commands: ReturnType<typeof usePowerKAskCopilotCommand> = [];
    const Probe = () => {
      commands = usePowerKAskCopilotCommand({ contextType: "work-item", name: "Renew", label: "OWNIT-12" });
      return commands[0]?.type === "action" ? (
        <button onClick={() => commands[0].type === "action" && commands[0].action({} as never)}>ask</button>
      ) : null;
    };
    render(<HookProbe renderContent={() => <Probe />} />);

    expect(commands).toHaveLength(1);
    expect(commands[0].group).toBe("contextual");
    expect(commands[0].modifierShortcut).toBe("cmd+shift+a");

    await user.click(screen.getByRole("button", { name: "ask" }));
    expect(String(store.focus.mock.calls[0][0])).toContain("OWNIT-12");
  });

  it("offers nothing when the inline entry points are switched off", () => {
    store.surfaces.inlineEntries = false;
    let commands: ReturnType<typeof usePowerKAskCopilotCommand> = [];
    const Probe = () => {
      commands = usePowerKAskCopilotCommand({ contextType: "page", name: "Handbook" });
      return null;
    };
    render(<HookProbe renderContent={() => <Probe />} />);
    expect(commands).toHaveLength(0);
  });
});

describe("useAskCopilotSelectionAction", () => {
  beforeEach(() => {
    store.surfaces.inlineEntries = true;
    store.focus.mockClear();
  });

  it("opens the copilot on the text the selection bar handed over", () => {
    contextStore.textSelection = "";
    let action: ReturnType<typeof useAskCopilotSelectionAction> | undefined;
    const Probe = () => {
      action = useAskCopilotSelectionAction();
      return null;
    };
    render(<HookProbe renderContent={() => <Probe />} />);

    action?.onAskCopilot?.({ text: "the lease runs out in March" });

    expect(store.focus).toHaveBeenCalledTimes(1);
    expect(contextStore.textSelection).toBe("the lease runs out in March");
  });

  it("offers no button when the copilot's inline entry points are switched off", () => {
    store.surfaces.inlineEntries = false;
    let action: ReturnType<typeof useAskCopilotSelectionAction> | undefined;
    const Probe = () => {
      action = useAskCopilotSelectionAction();
      return null;
    };
    render(<HookProbe renderContent={() => <Probe />} />);
    expect(action?.onAskCopilot).toBeUndefined();
  });
});
