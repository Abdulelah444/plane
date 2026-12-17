/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { beforeEach, describe, expect, it, vi } from "vitest";

// The store talks to the copilot over a service; stub it so behaviour is
// deterministic and the persistence queue can be flushed synchronously.
const mocks = vi.hoisted(() => ({
  streamCopilotTurn: vi.fn(),
  resumeCopilotTurn: vi.fn(),
  saveCopilotSession: vi.fn(),
  getCopilotSession: vi.fn(),
  clearCopilotSession: vi.fn(),
}));

vi.mock("@plane/services", () => ({
  AICopilotService: class {
    streamCopilotTurn = mocks.streamCopilotTurn;
    resumeCopilotTurn = mocks.resumeCopilotTurn;
    saveCopilotSession = mocks.saveCopilotSession;
    getCopilotSession = mocks.getCopilotSession;
    clearCopilotSession = mocks.clearCopilotSession;
  },
}));

import { CopilotStore } from "./copilot.store";

const flush = () => new Promise<void>((resolve) => setTimeout(resolve, 0));

beforeEach(() => {
  vi.resetAllMocks();
  mocks.streamCopilotTurn.mockResolvedValue(undefined);
  mocks.resumeCopilotTurn.mockResolvedValue(undefined);
  mocks.saveCopilotSession.mockResolvedValue(undefined);
  mocks.getCopilotSession.mockResolvedValue({ session_id: null, title: "", messages: [] });
  mocks.clearCopilotSession.mockResolvedValue(undefined);
});

describe("failed turns", () => {
  it("marks the assistant turn errored but keeps the user message", async () => {
    mocks.streamCopilotTurn.mockRejectedValueOnce({ error: "boom" });
    const store = new CopilotStore();

    await store.send("ws", "hello");

    expect(store.turns).toHaveLength(2);
    expect(store.turns[0].role).toBe("user");
    expect(store.turns[0].content).toBe("hello");
    expect(store.turns[1].state).toBe("error");
    expect(store.turns[1].error).toBe("boom");
  });

  it("persists the failed turn so it is not silently dropped", async () => {
    mocks.streamCopilotTurn.mockRejectedValueOnce({ error: "boom" });
    const store = new CopilotStore();

    await store.send("ws", "hello");
    await flush();

    const messages = mocks.saveCopilotSession.mock.calls.at(-1)?.[1].messages as
      | { role: string; content: string; error?: string }[]
      | undefined;
    const assistant = messages?.find((m) => m.role === "assistant");
    expect(assistant?.error).toBe("boom");
  });

  it("retry resends the user message without duplicating the transcript", async () => {
    mocks.streamCopilotTurn.mockRejectedValueOnce({ error: "boom" });
    mocks.streamCopilotTurn.mockResolvedValueOnce(undefined);
    const store = new CopilotStore();

    await store.send("ws", "hello");
    const assistantId = store.turns[1].id;

    await store.retry("ws", assistantId);

    expect(mocks.streamCopilotTurn).toHaveBeenCalledTimes(2);
    // Still one user message and one assistant bubble (same id, reused).
    expect(store.turns).toHaveLength(2);
    expect(store.turns[0].content).toBe("hello");
    expect(store.turns[1].id).toBe(assistantId);
    expect(store.turns[1].state).toBe("complete");
    expect(store.turns[1].error).toBeUndefined();
  });
});

describe("retrying a continuation", () => {
  it("skips writes the server already applied so they never run twice", async () => {
    const store = new CopilotStore();
    store.turns = [
      {
        id: "user-1",
        role: "user",
        content: "propose changes",
        state: "complete",
        actions: [],
        toolResults: [],
        steps: [],
      },
      {
        id: "assistant-1",
        role: "assistant",
        content: "Cards:",
        state: "error",
        error: "The copilot could not continue.",
        actions: [
          {
            id: "c1",
            tool: "create_work_item",
            arguments: { name: "Applied" },
            description: "Create Applied",
            status: "approved",
            applied: true,
          },
          {
            id: "c2",
            tool: "create_work_item",
            arguments: { name: "Pending" },
            description: "Create Pending",
            status: "approved",
            applied: false,
          },
        ],
        toolResults: [],
        steps: [],
      },
    ];

    await store.retry("ws", "assistant-1");

    expect(mocks.resumeCopilotTurn).toHaveBeenCalledTimes(1);
    const data = (mocks.resumeCopilotTurn.mock.calls[0] as [string, unknown])[1] as {
      decision: { outcomes: Array<Record<string, unknown>> };
    };
    expect(data.decision.outcomes).toEqual([
      { id: "c1", skipped: true },
      { id: "c2", approved: true, arguments: { name: "Pending" } },
    ]);
  });
});
