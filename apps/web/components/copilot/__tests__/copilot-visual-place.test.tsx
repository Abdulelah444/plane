/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { TAICopilotToolResult } from "@plane/types";

// The stores the menu reads, mocked the way the existing action tests do.
const copilot = vi.hoisted(() => ({ placeVisual: vi.fn() }));
const placeStore = vi.hoisted(() => ({ current: undefined as unknown }));

vi.mock("@/hooks/store/use-copilot", () => ({ useCopilot: () => copilot }));
vi.mock("@/hooks/store/use-issues", () => ({ useIssues: () => ({ issues: {} }) }));
vi.mock("@/hooks/store/use-project", () => ({
  useProject: () => ({ getProjectById: () => ({ id: "proj-1" }), getProjectByIdentifier: () => undefined }),
}));
vi.mock("@/hooks/store/use-router-params", () => ({
  useRouterParams: () => ({ workspaceSlug: "acme", projectId: "proj-1" }),
}));
vi.mock("@/hooks/store/use-place", () => ({ usePlace: () => placeStore.current }));
vi.mock("@plane/i18n", async () => await import("./test-i18n").then((module) => module.default));

// Propel's menu measures with a ResizeObserver and asks a viewport for its
// animations; jsdom implements neither.
if (typeof globalThis.ResizeObserver === "undefined") {
  globalThis.ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
}
if (typeof Element.prototype.getAnimations !== "function") {
  // A scroll viewport asks whether it has animations; jsdom has no answer.
  Object.assign(Element.prototype, { getAnimations: () => [] });
}

// Imported after the mocks, so the component sees them. The place store is the
// real one: the menu reads and writes the state a placement actually produces.
const { PlaceStore } = await import("@/store/place.store");
const place = new PlaceStore();
placeStore.current = place;
const { CopilotVisualPlace } = await import("../copilot-visual-place-menu");

const DIAGRAM = { kind: "mermaid" as const, diagram: "flowchart TD\n  a --> b", caption: "" };

const results = [
  {
    id: "call-1",
    tool: "search_work_items",
    arguments: {},
    result: { work_items: [{ id: "i1", identifier: "PROJ-1" }] },
  },
] as unknown as TAICopilotToolResult[];

const renderMenu = (named = results) =>
  render(
    <MemoryRouter initialEntries={["/acme/projects/proj-1"]}>
      <CopilotVisualPlace source={DIAGRAM} results={named} />
    </MemoryRouter>
  );

/** Open the Place menu and click one of its items. */
const choose = async (label: string | RegExp) => {
  const user = userEvent.setup();
  await user.click(screen.getByTestId("copilot-visual-place-trigger"));
  await user.click(await screen.findByText(label));
};

describe("CopilotVisualPlace", () => {
  beforeEach(() => {
    // A fresh place state per test: a previous placement's notice never leaks.
    place.states = {};
    copilot.placeVisual.mockReset();
    copilot.placeVisual.mockImplementation(async (_slug: string, args: { target: string; identifier?: string }) => {
      place.set(`mermaid:${DIAGRAM.diagram}`, {
        busy: null,
        notice: args.target === "work_item" ? `Placed in ${args.identifier}.` : "Saved.",
        failed: false,
      });
      return { ok: true, message: "Placed." };
    });
  });

  it("places into the work item the answer named, with the visual and the target", async () => {
    renderMenu();
    await choose(/Into PROJ-1/);
    expect(copilot.placeVisual).toHaveBeenCalledWith("acme", {
      source: DIAGRAM,
      target: "work_item",
      identifier: "PROJ-1",
      caption: "",
    });
    expect((await screen.findByTestId("copilot-visual-place-notice")).textContent).toContain("Placed in PROJ-1");
  });

  it("places into a new page", async () => {
    renderMenu();
    await choose(/new page/i);
    expect(copilot.placeVisual).toHaveBeenCalledWith("acme", {
      source: DIAGRAM,
      target: "page",
      identifier: undefined,
      caption: "",
    });
  });

  it("saves to the Vault", async () => {
    renderMenu();
    await choose(/Vault/);
    expect(copilot.placeVisual).toHaveBeenCalledWith("acme", {
      source: DIAGRAM,
      target: "vault",
      identifier: undefined,
      caption: "",
    });
  });

  it("carries the caption the person typed, not the one the model guessed", async () => {
    renderMenu();
    const user = userEvent.setup();
    await user.click(screen.getByTestId("copilot-visual-place-trigger"));
    await user.type(await screen.findByLabelText("Caption"), "Order flow");
    await user.click(await screen.findByText(/Into PROJ-1/));
    expect(copilot.placeVisual).toHaveBeenCalledWith(
      "acme",
      expect.objectContaining({ target: "work_item", identifier: "PROJ-1", caption: "Order flow" })
    );
  });

  it("offers the work item the person has open when the answer named none", async () => {
    renderMenu([]);
    await choose(/work item you have open/i);
    expect(copilot.placeVisual).toHaveBeenCalledWith(
      "acme",
      expect.objectContaining({ target: "work_item", identifier: undefined })
    );
  });

  it("shows a failure as an error, never as a success", async () => {
    copilot.placeVisual.mockImplementation(async () => {
      place.set(`mermaid:${DIAGRAM.diagram}`, { busy: null, notice: "Could not find PROJ-9.", failed: true });
      return { ok: false, message: "Could not find PROJ-9." };
    });
    renderMenu();
    await choose(/Into PROJ-1/);
    const notice = await screen.findByTestId("copilot-visual-place-notice");
    expect(notice.textContent).toContain("Could not find PROJ-9");
    expect(notice.className).toContain("text-danger-primary");
  });
});
