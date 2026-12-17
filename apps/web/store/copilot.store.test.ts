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
  createCopilotSession: vi.fn(),
  getCopilotSessions: vi.fn(),
  setCopilotSessionArchived: vi.fn(),
}));

vi.mock("@plane/services", () => ({
  AICopilotService: class {
    streamCopilotTurn = mocks.streamCopilotTurn;
    resumeCopilotTurn = mocks.resumeCopilotTurn;
    saveCopilotSession = mocks.saveCopilotSession;
    getCopilotSession = mocks.getCopilotSession;
    createCopilotSession = mocks.createCopilotSession;
    getCopilotSessions = mocks.getCopilotSessions;
    setCopilotSessionArchived = mocks.setCopilotSessionArchived;
  },
}));

import { CopilotStore } from "./copilot.store";

const flush = () => new Promise<void>((resolve) => setTimeout(resolve, 0));

const sessionPayload = (overrides: Partial<{ session_id: string | null; title: string; version: number }> = {}) => ({
  session_id: "s1",
  title: "",
  version: 1,
  is_archived: false,
  messages: [],
  ...overrides,
});

beforeEach(() => {
  vi.resetAllMocks();
  mocks.streamCopilotTurn.mockResolvedValue(undefined);
  mocks.resumeCopilotTurn.mockResolvedValue(undefined);
  mocks.saveCopilotSession.mockResolvedValue(sessionPayload());
  mocks.getCopilotSession.mockResolvedValue(sessionPayload({ session_id: null, version: 0 }));
  mocks.createCopilotSession.mockResolvedValue(sessionPayload({ session_id: "fresh", version: 0 }));
  mocks.getCopilotSessions.mockResolvedValue([]);
  mocks.setCopilotSessionArchived.mockResolvedValue(sessionPayload());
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

describe("session versioning", () => {
  it("sends the version it last saw with each save", async () => {
    mocks.streamCopilotTurn.mockResolvedValue(undefined);
    mocks.getCopilotSession.mockResolvedValue(sessionPayload({ session_id: "s7", version: 7 }));
    const store = new CopilotStore();

    await store.loadSession("ws");
    await store.send("ws", "hello");
    await flush();

    const { version } = mocks.saveCopilotSession.mock.calls.at(-1)![1] as { version: number };
    expect(version).toBe(7);
  });

  it("adopts the server's state when a save comes back as a version conflict", async () => {
    mocks.streamCopilotTurn.mockResolvedValue(undefined);
    mocks.saveCopilotSession.mockRejectedValue({ code: "version_conflict" });
    const store = new CopilotStore();

    await store.send("ws", "hello");
    await flush();

    // The stale local transcript is reconciled by reloading the server's version.
    expect(mocks.getCopilotSession).toHaveBeenCalled();
  });
});

describe("chat history", () => {
  it("newChat asks the server for a fresh session and clears the panel", async () => {
    mocks.createCopilotSession.mockResolvedValue(sessionPayload({ session_id: "fresh", version: 0 }));
    const store = new CopilotStore();
    store.turns = [
      { id: "u", role: "user", content: "old", state: "complete", actions: [], toolResults: [], steps: [] },
    ];

    await store.newChat("ws");

    expect(mocks.createCopilotSession).toHaveBeenCalledWith("ws");
    expect(store.turns).toHaveLength(0);
    expect(store.sessionId).toBe("fresh");
    expect(store.sessionVersion).toBe(0);
  });

  it("openSession adopts the reopened past chat as the active one", async () => {
    mocks.setCopilotSessionArchived.mockResolvedValue(
      sessionPayload({
        session_id: "past",
        title: "Old chat",
        version: 3,
      })
    );
    const store = new CopilotStore();

    await store.openSession("ws", "past");

    expect(mocks.setCopilotSessionArchived).toHaveBeenCalledWith("ws", "past", false);
    expect(store.sessionId).toBe("past");
    expect(store.sessionVersion).toBe(3);
    expect(store.turns).toHaveLength(0);
  });

  it("listHistory populates the history list", async () => {
    mocks.getCopilotSessions.mockResolvedValue([
      { id: "a", title: "T", is_archived: true, version: 1, updated_at: "x", message_count: 2, preview: "T" },
    ]);
    const store = new CopilotStore();

    await store.listHistory("ws");

    expect(store.sessions).toHaveLength(1);
    expect(store.sessions[0].id).toBe("a");
  });
});
