/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { beforeEach, describe, expect, it, vi } from "vitest";

// The store talks to the copilot over a service; stub it so the one Place path
// (proposal -> approve -> result) is exactly what the test asserts.
const mocks = vi.hoisted(() => ({
  createCopilotProposal: vi.fn(),
  resumeCopilotTurn: vi.fn(),
  startCopilotTurn: vi.fn(),
  streamCopilotTurnEvents: vi.fn(),
  saveCopilotSession: vi.fn(),
}));

vi.mock("@plane/services", () => ({
  AICopilotService: class {
    createCopilotProposal = mocks.createCopilotProposal;
    resumeCopilotTurn = mocks.resumeCopilotTurn;
    startCopilotTurn = mocks.startCopilotTurn;
    streamCopilotTurnEvents = mocks.streamCopilotTurnEvents;
    saveCopilotSession = mocks.saveCopilotSession;
  },
}));

const { CopilotStore } = await import("./copilot.store");
const { placeStore } = await import("./place.store");

/** Answer the one card the store minted, the way the resume endpoint does. */
const applies = (result: Record<string, unknown>) =>
  mocks.resumeCopilotTurn.mockImplementation(
    async (
      _slug: string,
      data: { decision: { outcomes: { id: string }[] } },
      handlers: { onEvent: (event: Record<string, unknown>) => void }
    ) => {
      const id = data.decision.outcomes[0].id;
      handlers.onEvent({ type: "card_status", id, status: "applied", result });
    }
  );

const DIAGRAM = {
  kind: "mermaid" as const,
  diagram: "flowchart TD\n  a --> b",
  caption: "The flow",
};

describe("CopilotStore.placeVisual", () => {
  beforeEach(() => {
    for (const mock of Object.values(mocks)) mock.mockReset();
    mocks.createCopilotProposal.mockResolvedValue({ id: "proposal-1" });
    mocks.saveCopilotSession.mockResolvedValue({ session_id: "s1", title: "", version: 1, messages: [] });
    placeStore.states = {};
  });

  it("places into a work item through the server's builder and the issue store", async () => {
    const store = new CopilotStore();
    store.workspaceSlug = "acme";
    store.rememberWorkItem({
      screen: [
        { type: "work_item", id: "PROJ-1" },
        { type: "project", id: "proj-1" },
      ],
    });
    applies({ kind: "mermaid", block: '<div data-block="true"></div>', prepared: true });
    const issues = {
      getIssueByIdentifier: vi.fn(() => ({ id: "issue-1", description_html: "<p>Existing</p>" })),
      updateIssue: vi.fn().mockResolvedValue(undefined),
    };
    store.setIssueStore(issues);

    const outcome = await store.placeVisual("acme", { source: DIAGRAM, target: "work_item" });

    // The block is the copilot's own: `mode: "prepare"` and nothing written.
    expect(mocks.createCopilotProposal).toHaveBeenCalledWith(
      "acme",
      expect.objectContaining({
        tool: "insert_visual",
        arguments: expect.objectContaining({
          target: "work_item",
          identifier: "PROJ-1",
          kind: "mermaid",
          mermaid: DIAGRAM.diagram,
          caption: "The flow",
          mode: "prepare",
          project_id: "proj-1",
        }),
      })
    );
    // …and it is appended through the app's own issue store.
    expect(issues.updateIssue).toHaveBeenCalledWith("acme", "proj-1", "issue-1", {
      description_html: '<p>Existing</p><div data-block="true"></div>',
    });
    expect(outcome.ok).toBe(true);
    // The place menu's state records the outcome, so the menu can show it.
    expect(placeStore.get(`mermaid:${DIAGRAM.diagram}`)?.notice).toContain("PROJ-1");

    // A work-item placement needs no model continuation: one approval is enough.
    expect(mocks.resumeCopilotTurn).toHaveBeenCalledWith(
      "acme",
      expect.objectContaining({ decision: { outcomes: [{ id: "proposal-1", approved: true }] } }),
      expect.anything()
    );
  });

  it("saves to the Vault through the same proposal, with no block written", async () => {
    const store = new CopilotStore();
    store.workspaceSlug = "acme";
    applies({ ref: "vault:4c1f4f38-0000-4000-8000-000000000001", saved: true });
    const source = { kind: "html" as const, html: "<!doctype html><p>x</p>", caption: "Dashboard" };

    const outcome = await store.placeVisual("acme", { source, target: "vault" });

    expect(mocks.createCopilotProposal).toHaveBeenCalledWith(
      "acme",
      expect.objectContaining({
        arguments: expect.objectContaining({ target: "vault", kind: "html", html: source.html }),
      })
    );
    expect(outcome).toEqual({ ok: true, message: "Saved to the project Vault." });
  });

  it("saves a page and hands back the route to open it", async () => {
    const store = new CopilotStore();
    store.workspaceSlug = "acme";
    store.rememberWorkItem({ screen: [{ type: "project", id: "proj-1" }] });
    applies({ id: "page-9", target: "page", inserted: true });

    const outcome = await store.placeVisual("acme", { source: DIAGRAM, target: "page" });

    expect(outcome.ok).toBe(true);
    expect(outcome.ok && outcome.message).toContain("/acme/projects/proj-1/pages/page-9");
  });

  it("reports a failed placement instead of claiming success", async () => {
    const store = new CopilotStore();
    store.workspaceSlug = "acme";
    store.rememberWorkItem({ screen: [{ type: "project", id: "proj-1" }] });
    mocks.resumeCopilotTurn.mockImplementation(
      async (
        _slug: string,
        data: { decision: { outcomes: { id: string }[] } },
        handlers: { onEvent: (event: Record<string, unknown>) => void }
      ) => {
        handlers.onEvent({
          type: "card_status",
          id: data.decision.outcomes[0].id,
          status: "failed",
          error: "A Mermaid diagram must start with a diagram keyword.",
        });
      }
    );

    const outcome = await store.placeVisual("acme", { source: DIAGRAM, target: "vault" });

    expect(outcome.ok).toBe(false);
    expect(outcome.ok === false && outcome.message).toContain("diagram keyword");
  });

  it("says what is missing when no work item is open", async () => {
    const store = new CopilotStore();
    store.workspaceSlug = "acme";

    const outcome = await store.placeVisual("acme", { source: DIAGRAM, target: "work_item" });

    expect(outcome).toEqual({ ok: false, message: "Open a work item, then place the visual in it." });
    expect(mocks.createCopilotProposal).not.toHaveBeenCalled();
  });
});

describe("CopilotStore.visualHistory", () => {
  it("sends the conversation's visuals back, deduplicated, so a reload draws them", async () => {
    const store = new CopilotStore();
    store.turns = [
      {
        id: "a",
        role: "assistant",
        content: "**Flow**\n\n```mermaid\nflowchart TD\n  a --> b\n```",
        state: "complete",
        actions: [],
        toolResults: [],
        steps: [],
      },
      {
        id: "b",
        role: "assistant",
        content: "```mermaid\nflowchart TD\n  a --> b\n```\n\n```ts\nx\n```",
        state: "complete",
        actions: [],
        toolResults: [],
        steps: [],
      },
    ];
    const attached = { kind: "mermaid", diagram: "flowchart TD\n  a --> b", caption: "Flow" };
    // One path for this behaviour: `send` carries the list to the server.
    mocks.startCopilotTurn.mockResolvedValue({ turn_id: "t1" });
    mocks.streamCopilotTurnEvents.mockImplementation(
      async (_slug: string, _id: string, handlers: { onEvent: (e: unknown) => void }) => {
        handlers.onEvent({ type: "done", proposed: [] });
      }
    );
    await store.send("acme", "and again?");

    expect(mocks.startCopilotTurn).toHaveBeenCalledWith(
      "acme",
      expect.objectContaining({ imported_visuals: [attached] })
    );
  });
});
