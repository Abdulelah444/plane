/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@plane/i18n", async () => await import("./test-i18n").then((module) => module.default));

// The stores the hooks read: the panel (`focus`) and its context layers.
const store = vi.hoisted(() => ({
  focus: vi.fn(),
  surfaces: { inlineEntries: true },
}));

const contextStore = vi.hoisted(() => ({
  writingSurface: null as Record<string, unknown> | null,
  textSelection: "",
  setTextSelection: vi.fn(),
  setWritingSurface: vi.fn((surface: Record<string, unknown> | null) => {
    contextStore.writingSurface = surface;
  }),
  clearWritingSurface: vi.fn(),
  get payload() {
    return { screen: [{ type: "page", id: "p", title: "Handbook", summary: {} }] };
  },
}));

vi.mock("@/hooks/store/use-copilot", () => ({ useCopilot: () => store }));
vi.mock("@/hooks/store/use-copilot-context", () => ({ useCopilotContextStore: () => contextStore }));

const service = vi.hoisted(() => ({
  streamInlineEdit: vi.fn(),
}));

vi.mock("@plane/services", () => ({
  AICopilotService: class {
    streamInlineEdit = service.streamInlineEdit;
  },
}));

import { InlineEditDialog, diffWords } from "../inline-edit-dialog";
import { useInlineEdit } from "../../../hooks/use-inline-edit";

/** A stream that hands back a finished draft at once. */
const streamOnce = (text: string) => {
  service.streamInlineEdit.mockImplementation(
    async (_slug: string, _params: unknown, handlers: { onEvent: (e: unknown) => void }) => {
      handlers.onEvent({ type: "text_delta", text });
      handlers.onEvent({ type: "done" });
    }
  );
};

describe("diffWords", () => {
  it("marks only the words that changed", () => {
    const parts = diffWords("the lease runs out in March", "the lease expires in March");
    const changed = parts.filter((part) => part.changed).map((part) => part.text.trim());
    expect(changed).toEqual(["expires"]);
    // Joined back, the parts are the draft, so nothing is lost in the review.
    expect(parts.map((part) => part.text).join("")).toBe("the lease expires in March");
  });

  it("marks everything when nothing is shared", () => {
    const parts = diffWords("alpha", "omega");
    expect(parts.filter((part) => part.changed).map((part) => part.text.trim())).toEqual(["omega"]);
  });
});

describe("InlineEditDialog", () => {
  const baseProps = {
    isOpen: true,
    draft: "the lease expires in March",
    isStreaming: false,
    error: null,
    needsPrompt: false,
    onAccept: vi.fn(),
    onDiscard: vi.fn(),
    onTryAgain: vi.fn(),
    onPromptSubmit: vi.fn(),
    onRunInBackground: vi.fn(),
  };

  beforeEach(() => {
    for (const fn of Object.values(baseProps)) if (typeof fn === "function") fn.mockClear();
  });

  it("reviews as a before/after diff, and accepting is one click", async () => {
    const user = userEvent.setup();
    render(<InlineEditDialog {...baseProps} task="improve" original="the lease runs out in March" />);

    expect(screen.getByRole("dialog")).toBeTruthy();
    expect(screen.getByText("Before")).toBeTruthy();
    expect(screen.getByTestId("inline-edit-diff")).toBeTruthy();
    // The changed word is marked, the kept words are not.
    const marks = screen.getByTestId("inline-edit-diff").querySelectorAll("mark");
    expect(Array.from(marks).map((mark) => mark.textContent?.trim())).toEqual(["expires"]);

    await user.click(screen.getByRole("button", { name: "Accept" }));
    expect(baseProps.onAccept).toHaveBeenCalledTimes(1);
  });

  it("discards on Escape", async () => {
    const user = userEvent.setup();
    render(<InlineEditDialog {...baseProps} />);
    await user.keyboard("{Escape}");
    expect(baseProps.onDiscard).toHaveBeenCalledTimes(1);
  });

  it("turns a written instruction into a better 'Try again'", async () => {
    const user = userEvent.setup();
    render(<InlineEditDialog {...baseProps} />);
    await user.type(screen.getByRole("textbox", { name: /Tell the AI what to change/i }), "shorter, keep the dates");
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(baseProps.onTryAgain).toHaveBeenCalledWith("shorter, keep the dates");
  });

  it("tries the same request again with no instruction", async () => {
    const user = userEvent.setup();
    render(<InlineEditDialog {...baseProps} />);
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(baseProps.onTryAgain).toHaveBeenCalledWith(undefined);
  });

  it("offers 'Run in background' only when the host has a Copilot", async () => {
    const user = userEvent.setup();
    const { rerender } = render(<InlineEditDialog {...baseProps} />);
    expect(screen.queryByRole("button", { name: "Run in background" })).toBeNull();

    rerender(<InlineEditDialog {...baseProps} canRunInBackground />);
    await user.click(screen.getByRole("button", { name: "Run in background" }));
    expect(baseProps.onRunInBackground).toHaveBeenCalledTimes(1);
  });

  it("asks for the free-form prompt first when the /ai task has none", () => {
    render(<InlineEditDialog {...baseProps} draft={null} needsPrompt />);
    expect(screen.getByRole("textbox", { name: "What should the AI write?" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Generate" })).toBeTruthy();
  });
});

describe("useInlineEdit", () => {
  beforeEach(() => {
    store.focus.mockClear();
    service.streamInlineEdit.mockReset();
    contextStore.setWritingSurface.mockClear();
    contextStore.writingSurface = null;
  });

  /** Render the hook with a button per behaviour, the way a writing surface uses it. */
  const Probe = () => {
    const { onInlineEdit, dialogProps } = useInlineEdit("acme");
    return (
      <>
        <button
          onClick={() =>
            void onInlineEdit({
              task: "improve",
              selection: "the lease runs out in March",
              document: "Renewal notes. the lease runs out in March",
              allowBackground: true,
              targetLabel: "the page body",
              original: "the lease runs out in March",
            })
          }
        >
          improve
        </button>
        <InlineEditDialog {...dialogProps} />
      </>
    );
  };

  it("names the surface in the dialog and can hand the request to the Copilot", async () => {
    streamOnce("the lease expires in March");
    const user = userEvent.setup();
    render(<Probe />);

    await user.click(screen.getByRole("button", { name: "improve" }));
    await waitFor(() => expect(screen.getByTestId("inline-edit-diff")).toBeTruthy());
    expect(screen.getByText("Replaces the text in the page body")).toBeTruthy();

    await user.click(screen.getByRole("button", { name: "Run in background" }));

    // The panel keeps the request *and* the text it is about, then opens with the ask.
    expect(contextStore.setWritingSurface).toHaveBeenCalledWith(
      expect.objectContaining({ label: "the page body", task: "improve", original: "the lease runs out in March" })
    );
    expect(store.focus).toHaveBeenCalledTimes(1);
    expect(String(store.focus.mock.calls[0][0])).toContain("page body");
    // The dialog is gone: the editor stops waiting.
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("recovers the original when the request did not say it", async () => {
    streamOnce("a draft");
    const user = userEvent.setup();
    const ProbeWithoutOriginal = () => {
      const { onInlineEdit, dialogProps } = useInlineEdit("acme");
      return (
        <>
          <button onClick={() => void onInlineEdit({ task: "shorten", selection: "keep me", allowBackground: true })}>
            shorten
          </button>
          <InlineEditDialog {...dialogProps} />
        </>
      );
    };
    render(<ProbeWithoutOriginal />);
    await user.click(screen.getByRole("button", { name: "shorten" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Run in background" })).toBeTruthy());
    await user.click(screen.getByRole("button", { name: "Run in background" }));
    expect(contextStore.setWritingSurface).toHaveBeenCalledWith(expect.objectContaining({ original: "keep me" }));
  });
});
