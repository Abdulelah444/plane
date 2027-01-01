/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { CopilotLauncher } from "../copilot-launcher";

vi.mock("@plane/i18n", async () => await import("./test-i18n").then((module) => module.default));

// The launcher only reads `isOpen`, `isStreaming`, `isApplyingDecision` and
// `needsAttention` from the store; a plain object stands in for it here.
const store = vi.hoisted(() => ({
  isOpen: false,
  isStreaming: false,
  isApplyingDecision: false,
  needsAttention: false,
  pendingSuggestionCount: 0,
  loadSuggestionCount: vi.fn(),
  // The launcher is an inline entry point; everything starts on.
  surfaces: { inlineEntries: true },
}));

vi.mock("@/hooks/store/use-copilot", () => ({
  useCopilot: () => store,
}));

// The spot is saved per person; the signed-in user is whoever the store says.
const userStore = vi.hoisted(() => ({ data: { id: "u-1" } }));
vi.mock("@/hooks/store/user", () => ({
  useUser: () => userStore,
}));

const renderLauncher = (overrides: { onOpen?: () => void } = {}) =>
  render(<CopilotLauncher onOpen={overrides.onOpen ?? vi.fn()} onCaptureTextSelection={vi.fn()} />);

describe("CopilotLauncher", () => {
  beforeEach(() => {
    store.isOpen = false;
    store.isStreaming = false;
    store.isApplyingDecision = false;
    store.needsAttention = false;
    store.pendingSuggestionCount = 0;
    store.loadSuggestionCount.mockReset();
    store.surfaces.inlineEntries = true;
  });

  it("opens when activated with Enter", async () => {
    const user = userEvent.setup();
    const onOpen = vi.fn();
    renderLauncher({ onOpen });

    const launcher = screen.getByTestId("copilot-launcher");
    launcher.focus();
    await user.keyboard("{Enter}");

    expect(onOpen).toHaveBeenCalledTimes(1);
  });

  it("opens when activated with Space", async () => {
    const user = userEvent.setup();
    const onOpen = vi.fn();
    renderLauncher({ onOpen });

    const launcher = screen.getByTestId("copilot-launcher");
    launcher.focus();
    await user.keyboard(" ");

    expect(onOpen).toHaveBeenCalledTimes(1);
  });

  it("opens when clicked with a pointer", async () => {
    const user = userEvent.setup();
    const onOpen = vi.fn();
    renderLauncher({ onOpen });

    await user.click(screen.getByTestId("copilot-launcher"));

    expect(onOpen).toHaveBeenCalledTimes(1);
  });

  it("reads the badge as '1 approval waiting' when attention is needed", () => {
    store.needsAttention = true;
    renderLauncher();

    expect(screen.getByTestId("copilot-launcher").getAttribute("aria-label")).toBe("Open copilot, 1 approval waiting");
  });

  it("counts open agent suggestions in the badge and reads them out", () => {
    store.pendingSuggestionCount = 3;
    render(<CopilotLauncher onOpen={vi.fn()} onCaptureTextSelection={vi.fn()} workspaceSlug="acme" />);

    expect(screen.getByTestId("copilot-launcher-badge").textContent).toBe("3");
    expect(screen.getByTestId("copilot-launcher").getAttribute("aria-label")).toBe(
      "Open copilot, 3 suggestions waiting"
    );
    expect(store.loadSuggestionCount).toHaveBeenCalledWith("acme");
  });

  it("reads a plain 'Open copilot' label when nothing needs attention", () => {
    renderLauncher();

    expect(screen.getByTestId("copilot-launcher").getAttribute("aria-label")).toBe("Open copilot");
  });

  it("is hidden when the inline entry points are switched off (Power-K still reaches the panel)", () => {
    store.surfaces.inlineEntries = false;
    renderLauncher();

    expect(screen.queryByTestId("copilot-launcher")).toBeNull();
  });

  it("is fixed to the window, 24px from the bottom-right corner by default, adding nothing to the page", () => {
    vi.spyOn(window, "innerWidth", "get").mockReturnValue(1440);
    vi.spyOn(window, "innerHeight", "get").mockReturnValue(900);
    renderLauncher();

    const launcher = screen.getByTestId("copilot-launcher");
    expect(launcher.className).toMatch(/\bfixed\b/);
    expect(launcher.className).not.toMatch(/\brelative\b/);
    // The default spot: the orb's box (80px) ends 24px short of each window edge.
    expect(launcher.style.left).toBe("1336px");
    expect(launcher.style.top).toBe("796px");
  });

  it("draws the orb where the person left it, inside the window", () => {
    window.localStorage.setItem("plane:copilot:launcher-geometry:u-1", JSON.stringify({ x: 100, y: 120 }));
    const { container } = renderLauncher();

    const launcher = screen.getByTestId("copilot-launcher");
    expect(launcher.style.left).toBe("100px");
    expect(launcher.style.top).toBe("120px");
    // The spot is a viewport coordinate: the orb is portalled into <body>, outside the app's layout.
    expect(container.contains(launcher)).toBe(false);
    expect(launcher.parentElement).toBe(document.body);

    window.localStorage.removeItem("plane:copilot:launcher-geometry:u-1");
  });

  it("corrects a spot that was saved off screen", () => {
    vi.spyOn(window, "innerWidth", "get").mockReturnValue(1024);
    vi.spyOn(window, "innerHeight", "get").mockReturnValue(600);
    window.localStorage.setItem("plane:copilot:launcher-geometry:u-1", JSON.stringify({ x: 5000, y: 5000 }));
    renderLauncher();

    const launcher = screen.getByTestId("copilot-launcher");
    // The orb is 80px: its top-left corner can be at most 944 x 520.
    expect(launcher.style.left).toBe("944px");
    expect(launcher.style.top).toBe("520px");

    window.localStorage.removeItem("plane:copilot:launcher-geometry:u-1");
  });
});
