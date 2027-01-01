/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { beforeEach, describe, expect, it, vi } from "vitest";

// plane imports
import type { TAICopilotSessionSummary } from "@plane/types";

// The store talks to the copilot over a service; stub it so behaviour is
// deterministic and the persistence queue can be flushed synchronously.
const mocks = vi.hoisted(() => ({
  startCopilotTurn: vi.fn(),
  streamCopilotTurnEvents: vi.fn(),
  cancelCopilotTurn: vi.fn(),
  resumeCopilotTurn: vi.fn(),
  reproposeProposal: vi.fn(),
  saveCopilotSession: vi.fn(),
  getCopilotSession: vi.fn(),
  createCopilotSession: vi.fn(),
  getCopilotSessions: vi.fn(),
  setCopilotSessionArchived: vi.fn(),
  renameCopilotSession: vi.fn(),
  setCopilotSessionPinned: vi.fn(),
  deleteCopilotSession: vi.fn(),
  getUserCopilotSettings: vi.fn(),
  updateUserCopilotSettings: vi.fn(),
  submitCopilotFeedback: vi.fn(),
}));

vi.mock("@plane/services", () => ({
  AICopilotService: class {
    startCopilotTurn = mocks.startCopilotTurn;
    streamCopilotTurnEvents = mocks.streamCopilotTurnEvents;
    cancelCopilotTurn = mocks.cancelCopilotTurn;
    resumeCopilotTurn = mocks.resumeCopilotTurn;
    reproposeProposal = mocks.reproposeProposal;
    saveCopilotSession = mocks.saveCopilotSession;
    getCopilotSession = mocks.getCopilotSession;
    createCopilotSession = mocks.createCopilotSession;
    getCopilotSessions = mocks.getCopilotSessions;
    setCopilotSessionArchived = mocks.setCopilotSessionArchived;
    renameCopilotSession = mocks.renameCopilotSession;
    setCopilotSessionPinned = mocks.setCopilotSessionPinned;
    deleteCopilotSession = mocks.deleteCopilotSession;
    getUserCopilotSettings = mocks.getUserCopilotSettings;
    updateUserCopilotSettings = mocks.updateUserCopilotSettings;
    submitCopilotFeedback = mocks.submitCopilotFeedback;
  },
}));

import { CopilotStore } from "./copilot.store";

const flush = () => new Promise<void>((resolve) => setTimeout(resolve, 0));

const sessionPayload = (
  overrides: Partial<{
    session_id: string | null;
    title: string;
    version: number;
    messages: unknown[];
  }> = {}
) => ({
  session_id: "s1",
  title: "",
  version: 1,
  is_archived: false,
  messages: [],
  ...overrides,
});

beforeEach(() => {
  // ``resetAllMocks`` keeps queued one-shot implementations, so a test that
  // never consumed its ``mockImplementationOnce`` would leak into the next one.
  vi.resetAllMocks();
  vi.clearAllMocks();
  mocks.startCopilotTurn.mockResolvedValue({ turn_id: "t1" });
  mocks.streamCopilotTurnEvents.mockResolvedValue(undefined);
  mocks.cancelCopilotTurn.mockResolvedValue(undefined);
  mocks.resumeCopilotTurn.mockResolvedValue(undefined);
  mocks.saveCopilotSession.mockResolvedValue(sessionPayload());
  mocks.getCopilotSession.mockResolvedValue(sessionPayload({ session_id: null, version: 0 }));
  mocks.createCopilotSession.mockResolvedValue(sessionPayload({ session_id: "fresh", version: 0 }));
  mocks.getCopilotSessions.mockResolvedValue({ sessions: [], total: 0, hasMore: false });
  mocks.setCopilotSessionArchived.mockResolvedValue(sessionPayload());
  mocks.getUserCopilotSettings.mockResolvedValue({ mode: "docked", dock_side: "right" });
  mocks.updateUserCopilotSettings.mockImplementation(async (data) => ({
    mode: data.mode ?? "docked",
    dock_side: data.dock_side ?? "right",
    always_show_diffs: data.always_show_diffs ?? true,
  }));
  mocks.submitCopilotFeedback.mockImplementation(async (_slug, data) => ({
    id: "f1",
    message_id: data.message_id,
    rating: data.rating,
    session_id: data.session_id ?? "s1",
  }));
});

describe("failed turns", () => {
  it("marks the assistant turn errored but keeps the user message", async () => {
    mocks.startCopilotTurn.mockRejectedValueOnce({ error: "boom" });
    const store = new CopilotStore();

    await store.send("ws", "hello");

    expect(store.turns).toHaveLength(2);
    expect(store.turns[0].role).toBe("user");
    expect(store.turns[0].content).toBe("hello");
    expect(store.turns[1].state).toBe("error");
    expect(store.turns[1].error).toBe("boom");
  });

  it("persists the failed turn so it is not silently dropped", async () => {
    mocks.startCopilotTurn.mockRejectedValueOnce({ error: "boom" });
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
    mocks.startCopilotTurn.mockRejectedValueOnce({ error: "boom" });
    mocks.startCopilotTurn.mockResolvedValueOnce({ turn_id: "t1" });
    const store = new CopilotStore();

    await store.send("ws", "hello");
    const assistantId = store.turns[1].id;

    await store.retry("ws", assistantId);

    expect(mocks.startCopilotTurn).toHaveBeenCalledTimes(2);
    // Still one user message and one assistant bubble (same id, reused).
    expect(store.turns).toHaveLength(2);
    expect(store.turns[0].content).toBe("hello");
    expect(store.turns[1].id).toBe(assistantId);
    expect(store.turns[1].state).toBe("complete");
    expect(store.turns[1].error).toBeUndefined();
  });
});

describe("send during a pending load", () => {
  it("shows the message at once and sends it after the older messages, in order", async () => {
    let settleLoad!: (value: unknown) => void;
    const gate = new Promise((resolve) => {
      settleLoad = resolve;
    });
    mocks.getCopilotSession.mockReturnValue(gate as Promise<never>);
    const store = new CopilotStore();

    const loading = store.loadSession("ws");
    const sent = store.send("ws", "hello again");

    // The turn appears immediately, before the older conversation has loaded.
    expect(store.turns.map((turn) => turn.content)).toEqual(["hello again", ""]);

    settleLoad(
      sessionPayload({
        session_id: "s1",
        version: 4,
        messages: [
          { role: "user", content: "first question" },
          { role: "assistant", content: "first answer" },
        ],
      })
    );
    await Promise.all([loading, sent]);
    await flush();

    // The older conversation comes first, then the new turn, in order.
    expect(store.turns.map((turn) => turn.content)).toEqual(["first question", "first answer", "hello again", ""]);
    // The model saw the full earlier history, ending in the new question.
    const { messages } = mocks.startCopilotTurn.mock.calls.at(-1)![1] as {
      messages: { role: string; content: string }[];
    };
    expect(messages.map((message) => message.content)).toEqual(["first question", "first answer", "hello again"]);
  });

  it("still sends the message when the load fails", async () => {
    let rejectLoad!: (reason?: unknown) => void;
    const gate = new Promise<void>((_resolve, reject) => {
      rejectLoad = reject;
    });
    mocks.getCopilotSession.mockReturnValue(gate as Promise<never>);
    const store = new CopilotStore();

    const loading = store.loadSession("ws");
    const sent = store.send("ws", "hello");

    rejectLoad({ error: "nope" });
    await loading;
    await sent;
    await flush();

    // The load failure is recorded, but the message was still sent and shown.
    expect(store.sessionLoadError).toBeTruthy();
    expect(store.turns.map((turn) => turn.content)).toEqual(["hello", ""]);
    const { messages } = mocks.startCopilotTurn.mock.calls.at(-1)![1] as {
      messages: { role: string; content: string }[];
    };
    expect(messages.map((message) => message.content)).toEqual(["hello"]);
  });

  it("blocks a second send while the load is pending, and leaves the busy state on", async () => {
    let settleLoad!: (value: unknown) => void;
    const gate = new Promise((resolve) => {
      settleLoad = resolve;
    });
    mocks.getCopilotSession.mockReturnValue(gate as Promise<never>);
    const store = new CopilotStore();

    const loading = store.loadSession("ws");
    const first = store.send("ws", "first");
    // The busy state is taken synchronously, before the load settles.
    expect(store.isStreaming).toBe(true);
    // A second message is refused, as it would be during any running turn.
    await store.send("ws", "second");
    expect(mocks.startCopilotTurn).not.toHaveBeenCalled();

    settleLoad(sessionPayload({ session_id: "s1", version: 1, messages: [] }));
    await Promise.all([loading, first]);
    await flush();

    expect(mocks.startCopilotTurn).toHaveBeenCalledTimes(1);
    expect(store.turns.map((turn) => turn.content)).toEqual(["first", ""]);
    expect(store.isStreaming).toBe(false);
  });

  it("Stop works while the send is still waiting for the load", async () => {
    let settleLoad!: (value: unknown) => void;
    const gate = new Promise((resolve) => {
      settleLoad = resolve;
    });
    mocks.getCopilotSession.mockReturnValue(gate as Promise<never>);
    const store = new CopilotStore();

    const loading = store.loadSession("ws");
    const sent = store.send("ws", "hello");

    store.cancel();
    await sent;
    settleLoad(
      sessionPayload({
        session_id: "s1",
        version: 1,
        messages: [{ role: "user", content: "older" }],
      })
    );
    await loading;
    await flush();

    // No model call, the message stays behind the older history, the turn is
    // settled as stopped, and the busy state is released.
    expect(mocks.startCopilotTurn).not.toHaveBeenCalled();
    expect(store.turns.map((turn) => turn.content)).toEqual(["older", "hello", ""]);
    expect(store.turns[2].state).toBe("stopped");
    expect(store.turns[2].stopped).toBe(true);
    expect(store.isStreaming).toBe(false);
  });

  it("Stop releases the busy state at once, before the load has settled", async () => {
    let settleLoad!: (value: unknown) => void;
    const gate = new Promise((resolve) => {
      settleLoad = resolve;
    });
    mocks.getCopilotSession.mockReturnValue(gate as Promise<never>);
    const store = new CopilotStore();

    const loading = store.loadSession("ws");
    const sent = store.send("ws", "hello");

    store.cancel();
    await sent;
    // The send settled and the composer is free at once, while the load is
    // still pending.
    expect(store.isStreaming).toBe(false);
    expect(mocks.startCopilotTurn).not.toHaveBeenCalled();

    settleLoad(sessionPayload({ session_id: "s1", version: 1, messages: [] }));
    await loading;
    await flush();
    // Once the chat lands, the stopped turn is settled and still in the chat.
    expect(mocks.startCopilotTurn).not.toHaveBeenCalled();
    expect(store.turns.map((turn) => turn.content)).toEqual(["hello", ""]);
    expect(store.turns[1].state).toBe("stopped");
    expect(store.turns[1].stopped).toBe(true);
  });
});

describe("send while a chat switch is pending", () => {
  it("sends before a new chat is created, and saves the message in the fresh chat", async () => {
    let settleNewChat!: (value: unknown) => void;
    const gate = new Promise((resolve) => {
      settleNewChat = resolve;
    });
    mocks.createCopilotSession.mockReturnValue(gate as Promise<never>);
    mocks.saveCopilotSession.mockResolvedValue(sessionPayload({ session_id: "fresh", version: 1 }));
    const store = new CopilotStore();
    store.turns = [turn("u", "user", "old chat question"), turn("a", "assistant", "old chat answer")];

    const switching = store.newChat("ws");
    const sent = store.send("ws", "hello fresh");

    // The message shows at once; the switch is still pending.
    expect(store.turns.map((t) => t.content)).toEqual(["old chat question", "old chat answer", "hello fresh", ""]);
    expect(mocks.startCopilotTurn).not.toHaveBeenCalled();

    settleNewChat(sessionPayload({ session_id: "fresh", version: 0, messages: [] }));
    await Promise.all([switching, sent]);
    await flush();

    // The message is the first turn of the fresh chat, with the fresh chat's (empty) history.
    expect(store.turns.map((turn) => turn.content)).toEqual(["hello fresh", ""]);
    expect(store.sessionId).toBe("fresh");
    const { messages } = mocks.startCopilotTurn.mock.calls.at(-1)![1] as {
      messages: { role: string; content: string }[];
    };
    expect(messages.map((message) => message.content)).toEqual(["hello fresh"]);
  });

  it("still sends the message when starting a new chat fails", async () => {
    let rejectNewChat!: (reason?: unknown) => void;
    const gate = new Promise<void>((_resolve, reject) => {
      rejectNewChat = reject;
    });
    mocks.createCopilotSession.mockReturnValue(gate as Promise<never>);
    const store = new CopilotStore();

    const switching = store.newChat("ws");
    const sent = store.send("ws", "hello fresh");
    rejectNewChat(new Error("nope"));
    await Promise.all([switching, sent]);
    await flush();

    // The failed switch clears the panel as before, but the message is kept and sent.
    expect(store.turns.map((turn) => turn.content)).toEqual(["hello fresh", ""]);
    const { messages } = mocks.startCopilotTurn.mock.calls.at(-1)![1] as {
      messages: { role: string; content: string }[];
    };
    expect(messages.map((message) => message.content)).toEqual(["hello fresh"]);
  });

  it("waits for an opened chat and sends with that chat's history, in order", async () => {
    let settleOpen!: (value: unknown) => void;
    const gate = new Promise((resolve) => {
      settleOpen = resolve;
    });
    mocks.setCopilotSessionArchived.mockReturnValue(gate as Promise<never>);
    mocks.saveCopilotSession.mockResolvedValue(sessionPayload({ session_id: "past", version: 4 }));
    const store = new CopilotStore();

    const opening = store.openSession("ws", "past");
    const sent = store.send("ws", "hello past");

    expect(store.turns.map((t) => t.content)).toEqual(["hello past", ""]);
    expect(mocks.startCopilotTurn).not.toHaveBeenCalled();

    settleOpen(
      sessionPayload({
        session_id: "past",
        version: 3,
        messages: [
          { role: "user", content: "older user" },
          { role: "assistant", content: "older assistant" },
        ],
      })
    );
    await Promise.all([opening, sent]);
    await flush();

    expect(store.sessionId).toBe("past");
    expect(store.turns.map((turn) => turn.content)).toEqual(["older user", "older assistant", "hello past", ""]);
    const { messages } = mocks.startCopilotTurn.mock.calls.at(-1)![1] as {
      messages: { role: string; content: string }[];
    };
    expect(messages.map((message) => message.content)).toEqual(["older user", "older assistant", "hello past"]);
  });

  it("sends to the chat that stays open when opening fails", async () => {
    let rejectOpen!: (reason?: unknown) => void;
    const gate = new Promise<void>((_resolve, reject) => {
      rejectOpen = reject;
    });
    mocks.setCopilotSessionArchived.mockReturnValue(gate as Promise<never>);
    const store = new CopilotStore();
    store.turns = [turn("u", "user", "current question"), turn("a", "assistant", "current answer")];

    const opening = store.openSession("ws", "past");
    const sent = store.send("ws", "hello current");
    rejectOpen(new Error("nope"));
    await Promise.all([opening, sent]);
    await flush();

    // The failed switch leaves the current chat untouched, and the message
    // joins that chat after its own messages.
    expect(store.turns.map((turn) => turn.content)).toEqual([
      "current question",
      "current answer",
      "hello current",
      "",
    ]);
    const { messages } = mocks.startCopilotTurn.mock.calls.at(-1)![1] as {
      messages: { role: string; content: string }[];
    };
    expect(messages.map((message) => message.content)).toEqual(["current question", "current answer", "hello current"]);
  });

  it("a superseded newChat that fails late never wipes the chat the newer switch opened", async () => {
    let rejectCreate!: (reason?: unknown) => void;
    const createGate = new Promise<void>((_resolve, reject) => {
      rejectCreate = reject;
    });
    mocks.createCopilotSession.mockReturnValue(createGate as Promise<never>);
    mocks.setCopilotSessionArchived.mockResolvedValue(
      sessionPayload({
        session_id: "s2",
        version: 2,
        messages: [{ role: "user", content: "old s2" }],
      })
    );
    const store = new CopilotStore();

    const creating = store.newChat("ws");
    await store.openSession("ws", "s2");
    expect(store.sessionId).toBe("s2");
    expect(store.turns.map((turn) => turn.content)).toEqual(["old s2"]);

    // The older newChat fails after the newer openSession already landed.
    rejectCreate(new Error("nope"));
    await creating;

    expect(store.sessionId).toBe("s2");
    expect(store.turns.map((turn) => turn.content)).toEqual(["old s2"]);
  });

  it("a superseded load that fails late never wipes the chat the newer switch opened", async () => {
    let rejectLoad!: (reason?: unknown) => void;
    const loadGate = new Promise<void>((_resolve, reject) => {
      rejectLoad = reject;
    });
    mocks.getCopilotSession.mockReturnValue(loadGate as Promise<never>);
    mocks.setCopilotSessionArchived.mockResolvedValue(
      sessionPayload({
        session_id: "s2",
        version: 2,
        messages: [{ role: "user", content: "old s2" }],
      })
    );
    const store = new CopilotStore();

    const loading = store.loadSession("ws");
    await store.openSession("ws", "s2");
    expect(store.sessionId).toBe("s2");
    expect(store.turns.map((turn) => turn.content)).toEqual(["old s2"]);

    rejectLoad(new Error("nope"));
    await loading;

    expect(store.sessionId).toBe("s2");
    expect(store.turns.map((turn) => turn.content)).toEqual(["old s2"]);
    expect(store.sessionLoadError).toBeNull();
  });

  it("a superseded load that settles late never clears the newer switch's loading state", async () => {
    let settleLoad!: (value: unknown) => void;
    const loadGate = new Promise((resolve) => {
      settleLoad = resolve;
    });
    let settleOpen!: (value: unknown) => void;
    const openGate = new Promise((resolve) => {
      settleOpen = resolve;
    });
    mocks.getCopilotSession.mockReturnValue(loadGate as Promise<never>);
    mocks.setCopilotSessionArchived.mockReturnValue(openGate as Promise<never>);
    const store = new CopilotStore();

    const loading = store.loadSession("ws");
    expect(store.isLoadingSession).toBe(true);
    const opening = store.openSession("ws", "s2");
    // The newer switch is still pending: the panel is still loading.
    expect(store.isLoadingSession).toBe(true);

    // The older load settles while the newer open is still in flight.
    settleLoad(sessionPayload({ session_id: "s1", version: 1, messages: [] }));
    await loading;
    // The newer switch's loading state must still be on.
    expect(store.isLoadingSession).toBe(true);

    settleOpen(sessionPayload({ session_id: "s2", version: 2, messages: [] }));
    await opening;
    expect(store.isLoadingSession).toBe(false);
    expect(store.sessionId).toBe("s2");
  });

  it("clears the loading flag when a load is superseded by a successful newChat", async () => {
    let rejectLoad!: (reason?: unknown) => void;
    const loadGate = new Promise<void>((_resolve, reject) => {
      rejectLoad = reject;
    });
    mocks.getCopilotSession.mockReturnValue(loadGate as Promise<never>);
    mocks.createCopilotSession.mockResolvedValue(sessionPayload({ session_id: "fresh", version: 0 }));
    const store = new CopilotStore();

    const loading = store.loadSession("ws");
    expect(store.isLoadingSession).toBe(true);
    await store.newChat("ws");
    // The new chat landed while the load is still pending: no skeleton.
    expect(store.isLoadingSession).toBe(false);
    expect(store.sessionId).toBe("fresh");

    // The old load failing late changes nothing.
    rejectLoad(new Error("nope"));
    await loading;
    expect(store.isLoadingSession).toBe(false);
    expect(store.sessionId).toBe("fresh");
  });

  it("clears the loading flag when a load is superseded by a failing newChat", async () => {
    let rejectLoad!: (reason?: unknown) => void;
    const loadGate = new Promise<void>((_resolve, reject) => {
      rejectLoad = reject;
    });
    mocks.getCopilotSession
      .mockReturnValueOnce(loadGate as Promise<never>)
      .mockResolvedValue(
        sessionPayload({ session_id: "current", version: 1, messages: [{ role: "user", content: "the current chat" }] })
      );
    mocks.createCopilotSession.mockRejectedValue(new Error("nope"));
    const store = new CopilotStore();

    const loading = store.loadSession("ws");
    await store.newChat("ws");
    await flush();
    await flush();
    // The failed new chat settled: the skeleton is gone, and the chat reloads
    // so the panel is not left empty.
    expect(store.isLoadingSession).toBe(false);
    expect(store.sessionId).toBe("current");
    expect(store.turns.map((turn) => turn.content)).toEqual(["the current chat"]);
    expect(mocks.getCopilotSession).toHaveBeenCalledTimes(2);
    rejectLoad(new Error("nope"));
    await loading;
    expect(store.isLoadingSession).toBe(false);
    expect(store.sessionId).toBe("current");
  });

  it("clears the loading flag when a load is superseded by a failing openSession", async () => {
    let rejectLoad!: (reason?: unknown) => void;
    const loadGate = new Promise<void>((_resolve, reject) => {
      rejectLoad = reject;
    });
    mocks.getCopilotSession
      .mockReturnValueOnce(loadGate as Promise<never>)
      .mockResolvedValue(
        sessionPayload({ session_id: "current", version: 1, messages: [{ role: "user", content: "the current chat" }] })
      );
    mocks.setCopilotSessionArchived.mockRejectedValue(new Error("nope"));
    const store = new CopilotStore();

    const loading = store.loadSession("ws");
    await store.openSession("ws", "s2");
    await flush();
    await flush();
    expect(store.isLoadingSession).toBe(false);
    // The superseded load's chat was discarded, so the current chat is loaded again.
    expect(store.sessionId).toBe("current");
    expect(store.turns.map((turn) => turn.content)).toEqual(["the current chat"]);
    expect(mocks.getCopilotSession).toHaveBeenCalledTimes(2);
    rejectLoad(new Error("nope"));
    await loading;
    expect(store.isLoadingSession).toBe(false);
    expect(store.sessionId).toBe("current");
  });

  it("loads the current chat when a failed openSession superseded the first load", async () => {
    let rejectLoad!: (reason?: unknown) => void;
    const loadGate = new Promise<void>((_resolve, reject) => {
      rejectLoad = reject;
    });
    mocks.getCopilotSession.mockReturnValueOnce(loadGate as Promise<never>).mockResolvedValueOnce(
      sessionPayload({
        session_id: "current",
        version: 1,
        messages: [{ role: "user", content: "the current chat" }],
      })
    );
    mocks.setCopilotSessionArchived.mockRejectedValue(new Error("nope"));
    const store = new CopilotStore();

    const loading = store.loadSession("ws");
    await store.openSession("ws", "s2");
    rejectLoad(new Error("nope"));
    await loading;
    await flush();
    await flush();

    // The panel is not left empty: the workspace's current chat is there.
    expect(store.sessionId).toBe("current");
    expect(store.turns.map((turn) => turn.content)).toEqual(["the current chat"]);
    expect(store.isLoadingSession).toBe(false);
  });

  it("a stopped message from a superseded load never lands in the chat a newer switch opened", async () => {
    let settleLoad!: (value: unknown) => void;
    const loadGate = new Promise((resolve) => {
      settleLoad = resolve;
    });
    mocks.getCopilotSession.mockReturnValue(loadGate as Promise<never>);
    mocks.setCopilotSessionArchived.mockResolvedValue(
      sessionPayload({
        session_id: "s2",
        version: 2,
        messages: [{ role: "user", content: "old s2" }],
      })
    );
    const store = new CopilotStore();

    const loading = store.loadSession("ws");
    const sent = store.send("ws", "for s1");
    store.cancel();
    await sent;

    // A newer switch opens s2 while the old load is still pending.
    await store.openSession("ws", "s2");
    expect(store.sessionId).toBe("s2");
    expect(store.turns.map((turn) => turn.content)).toEqual(["old s2"]);

    // The old load lands afterwards: the stopped message must not be added to s2.
    settleLoad(
      sessionPayload({
        session_id: "s1",
        version: 1,
        messages: [{ role: "user", content: "old s1" }],
      })
    );
    await loading;
    await flush();

    expect(store.sessionId).toBe("s2");
    expect(store.turns.map((turn) => turn.content)).toEqual(["old s2"]);
  });
});

describe("stopping a turn", () => {
  it("marks the assistant turn stopped when the stream emits a stopped event", async () => {
    mocks.streamCopilotTurnEvents.mockImplementation(async (_slug, _turnId, handlers) => {
      handlers.onEvent({ type: "text_delta", text: "partial answer" });
      handlers.onEvent({ type: "stopped" });
    });
    const store = new CopilotStore();

    await store.send("ws", "hello");

    const assistant = store.turns[1];
    expect(assistant.stopped).toBe(true);
    // A stopped turn is a distinct state, never "complete", so the panel shows
    // the "Stopped." note instead of the finished-answer follow-ups.
    expect(assistant.state).toBe("stopped");
    expect(assistant.content).toBe("partial answer");
  });

  it("requests a server-side stop when cancelled mid-turn", async () => {
    let resolveStream: (() => void) | undefined;
    mocks.streamCopilotTurnEvents.mockImplementation(
      async () =>
        new Promise<void>((resolve) => {
          resolveStream = resolve;
        })
    );
    const store = new CopilotStore();
    const sendPromise = store.send("ws", "hello");
    await flush();

    store.cancel();

    expect(mocks.cancelCopilotTurn).toHaveBeenCalledWith("ws", "t1");

    resolveStream?.();
    await sendPromise;
  });
});

describe("continuing a turn that ran out of steps", () => {
  it("replays the conversation with the stored context and resets the budget flag", async () => {
    mocks.startCopilotTurn.mockResolvedValue({ turn_id: "t1" });
    mocks.streamCopilotTurnEvents.mockImplementation(async (_slug, _turnId, handlers) => {
      handlers.onEvent({ type: "text_delta", text: "the rest of the answer" });
      handlers.onEvent({ type: "done" });
    });
    const store = new CopilotStore();
    store.turns = [
      { id: "u", role: "user", content: "hello", state: "complete", actions: [], toolResults: [], steps: [] },
      {
        id: "a",
        role: "assistant",
        content: "partial",
        state: "complete",
        budgetExhausted: true,
        actions: [],
        toolResults: [],
        steps: [],
      },
    ];

    await store.continueTurn("ws", "a");

    expect(mocks.startCopilotTurn).toHaveBeenCalledTimes(1);
    const turn = store.turns[1];
    expect(turn.budgetExhausted).toBe(false);
    expect(turn.state).toBe("complete");
    expect(turn.content).toBe("partialthe rest of the answer");
    // The continuation carries the last sent context, not an empty one.
    const data = (mocks.startCopilotTurn.mock.calls[0] as [string, unknown])[1] as { context?: unknown };
    expect("context" in data).toBe(true);
  });

  it("ignores a turn that did not run out of steps", async () => {
    const store = new CopilotStore();
    store.turns = [
      { id: "u", role: "user", content: "hello", state: "complete", actions: [], toolResults: [], steps: [] },
      { id: "a", role: "assistant", content: "done", state: "complete", actions: [], toolResults: [], steps: [] },
    ];

    await store.continueTurn("ws", "a");

    expect(mocks.startCopilotTurn).not.toHaveBeenCalled();
  });
});

describe("retrying a continuation", () => {
  it("re-sends approved writes; the server replays applied ones instead of re-running", async () => {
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
    // Both approved writes ride along; the server replays an already-applied
    // proposal's stored result instead of executing it a second time.
    expect(data.decision.outcomes).toEqual([
      { id: "c1", approved: true, arguments: { name: "Applied" } },
      { id: "c2", approved: true, arguments: { name: "Pending" } },
    ]);
  });
});

describe("approving a card", () => {
  it("marks the card pending, not optimistically approved", async () => {
    const store = new CopilotStore();
    store.turns = [
      { id: "u", role: "user", content: "hi", state: "complete", actions: [], toolResults: [], steps: [] },
      {
        id: "a",
        role: "assistant",
        content: "",
        state: "complete",
        actions: [{ id: "c", tool: "create_work_item", arguments: {}, description: "x", status: "waiting" }],
        toolResults: [],
        steps: [],
      },
    ];

    await store.approve("ws", "c");

    // The card is decided-but-unapplied, never painted "approved" up front.
    expect(store.turns[1].actions[0].status).toBe("pending");

    await flush();
    const data = (mocks.resumeCopilotTurn.mock.calls[0] as [string, unknown])[1] as {
      decision: { outcomes: Array<Record<string, unknown>> };
    };
    expect(data.decision.outcomes).toEqual([{ id: "c", approved: true, arguments: {} }]);
  });
});

describe("reproposing an expired card", () => {
  it("mints a fresh server proposal id instead of resetting the old one", async () => {
    mocks.reproposeProposal.mockResolvedValue({
      id: "new-id",
      proposal_id: "new-id",
      tool: "create_work_item",
      arguments: { name: "X" },
      description: "Create X",
      proposed_at: "2026-01-01T00:00:00Z",
      expires_at: "2026-01-02T00:00:00Z",
      editable_fields: [],
    });
    const store = new CopilotStore();
    store.turns = [
      {
        id: "a",
        role: "assistant",
        content: "",
        state: "complete",
        actions: [
          {
            id: "old-id",
            tool: "create_work_item",
            arguments: { name: "X" },
            description: "Create X",
            status: "expired",
          },
        ],
        toolResults: [],
        steps: [],
      },
    ];

    await store.repropose("ws", "old-id");

    const card = store.turns[0].actions[0];
    expect(mocks.reproposeProposal).toHaveBeenCalledWith("ws", "old-id");
    expect(card.id).toBe("new-id");
    expect(card.status).toBe("waiting");
  });
});

describe("session versioning", () => {
  it("sends the version it last saw with each save", async () => {
    mocks.startCopilotTurn.mockResolvedValue({ turn_id: "t1" });
    mocks.getCopilotSession.mockResolvedValue(sessionPayload({ session_id: "s7", version: 7 }));
    const store = new CopilotStore();

    await store.loadSession("ws");
    await store.send("ws", "hello");
    await flush();

    const { version } = mocks.saveCopilotSession.mock.calls.at(-1)![1] as { version: number };
    expect(version).toBe(7);
  });

  it("adopts the server's state when a save comes back as a version conflict", async () => {
    mocks.startCopilotTurn.mockResolvedValue({ turn_id: "t1" });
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
    mocks.getCopilotSessions.mockResolvedValue({ sessions: [summary("a")], total: 1, hasMore: false });
    const store = new CopilotStore();

    await store.listHistory("ws");

    expect(store.sessions).toHaveLength(1);
    expect(store.sessions[0].id).toBe("a");
  });
});

const summary = (id: string, overrides: Partial<TAICopilotSessionSummary> = {}): TAICopilotSessionSummary => ({
  id,
  title: id,
  is_archived: true,
  is_pinned: false,
  version: 1,
  updated_at: "2026-12-01T10:00:00Z",
  message_count: 2,
  preview: id,
  ...overrides,
});

describe("chat history: search and paging", () => {
  it("asks for one page and stores the total and whether more follow", async () => {
    mocks.getCopilotSessions.mockResolvedValue({ sessions: [summary("a")], total: 41, hasMore: true });
    const store = new CopilotStore();

    await store.listHistory("ws");

    expect(mocks.getCopilotSessions).toHaveBeenCalledWith("ws", {
      search: undefined,
      limit: CopilotStore.HISTORY_PAGE_SIZE,
      offset: 0,
    });
    expect(store.historyTotal).toBe(41);
    expect(store.historyHasMore).toBe(true);
  });

  it("passes the search term to the server and records it", async () => {
    const store = new CopilotStore();

    await store.listHistory("ws", "  deployment ");

    expect(mocks.getCopilotSessions).toHaveBeenCalledWith("ws", {
      search: "deployment",
      limit: CopilotStore.HISTORY_PAGE_SIZE,
      offset: 0,
    });
    expect(store.historySearch).toBe("deployment");
  });

  it("loadMoreHistory appends the next page without duplicates", async () => {
    mocks.getCopilotSessions
      .mockResolvedValueOnce({ sessions: [summary("a"), summary("b")], total: 3, hasMore: true })
      .mockResolvedValueOnce({ sessions: [summary("b"), summary("c")], total: 3, hasMore: false });
    const store = new CopilotStore();
    await store.listHistory("ws");

    await store.loadMoreHistory("ws");

    expect(mocks.getCopilotSessions).toHaveBeenLastCalledWith("ws", {
      search: undefined,
      limit: CopilotStore.HISTORY_PAGE_SIZE,
      offset: 2,
    });
    expect(store.sessions.map((session) => session.id)).toEqual(["a", "b", "c"]);
    expect(store.historyHasMore).toBe(false);
  });

  it("loadMoreHistory does nothing when there is no next page", async () => {
    mocks.getCopilotSessions.mockResolvedValue({ sessions: [summary("a")], total: 1, hasMore: false });
    const store = new CopilotStore();
    await store.listHistory("ws");
    mocks.getCopilotSessions.mockClear();

    await store.loadMoreHistory("ws");

    expect(mocks.getCopilotSessions).not.toHaveBeenCalled();
  });

  it("keeps the search term when loading the next page", async () => {
    mocks.getCopilotSessions
      .mockResolvedValueOnce({ sessions: [summary("a")], total: 30, hasMore: true })
      .mockResolvedValueOnce({ sessions: [summary("b")], total: 30, hasMore: true });
    const store = new CopilotStore();
    await store.listHistory("ws", "ownit");

    await store.loadMoreHistory("ws");

    expect(mocks.getCopilotSessions).toHaveBeenLastCalledWith("ws", {
      search: "ownit",
      limit: CopilotStore.HISTORY_PAGE_SIZE,
      offset: 1,
    });
  });

  it("a slow answer for an old search never overwrites the current one", async () => {
    // A request still in flight when the next search starts: it only settles
    // once the fresh search has already landed.
    const deferred: { settle: () => void } = { settle: () => {} };
    const gate = new Promise<void>((resolve) => {
      deferred.settle = resolve;
    });
    mocks.getCopilotSessions
      .mockImplementationOnce(async () => {
        await gate;
        return { sessions: [summary("stale")], total: 1, hasMore: false };
      })
      .mockResolvedValueOnce({ sessions: [summary("fresh")], total: 1, hasMore: false });
    const store = new CopilotStore();

    const stale = store.listHistory("ws", "old");
    await store.listHistory("ws", "new");
    deferred.settle();
    await stale;

    expect(store.sessions.map((session) => session.id)).toEqual(["fresh"]);
    expect(store.isLoadingHistory).toBe(false);
  });

  it("a failed load clears the list and says so", async () => {
    mocks.getCopilotSessions.mockRejectedValue({ error: "nope" });
    const store = new CopilotStore();

    await store.listHistory("ws");

    expect(store.sessions).toEqual([]);
    expect(store.historyLoadError).toBeTruthy();
    expect(store.isLoadingHistory).toBe(false);
  });
});

describe("chat history: rename, pin, delete", () => {
  it("renameSession shows the new title and takes the server's answer", async () => {
    mocks.getCopilotSessions.mockResolvedValue({ sessions: [summary("a")], total: 1, hasMore: false });
    mocks.renameCopilotSession.mockResolvedValue(sessionPayload({ session_id: "a", title: "Shipping plan" }));
    const store = new CopilotStore();
    await store.listHistory("ws");

    await store.renameSession("ws", "a", "  Shipping plan  ");

    expect(mocks.renameCopilotSession).toHaveBeenCalledWith("ws", "a", "  Shipping plan  ");
    expect(store.sessions[0].title).toBe("Shipping plan");
  });

  it("renameSession restores the old title when the server refuses", async () => {
    mocks.getCopilotSessions.mockResolvedValue({
      sessions: [summary("a", { title: "Old" })],
      total: 1,
      hasMore: false,
    });
    mocks.renameCopilotSession.mockRejectedValue({ error: "no" });
    const store = new CopilotStore();
    await store.listHistory("ws");

    await store.renameSession("ws", "a", "New");

    expect(store.sessions[0].title).toBe("Old");
  });

  it("setSessionPinned pins the chat, sorts it first and re-reads the list", async () => {
    mocks.getCopilotSessions
      .mockResolvedValueOnce({
        sessions: [summary("new"), summary("old", { updated_at: "2026-11-01T10:00:00Z" })],
        total: 2,
        hasMore: false,
      })
      .mockResolvedValueOnce({
        sessions: [summary("old", { is_pinned: true }), summary("new")],
        total: 2,
        hasMore: false,
      });
    mocks.setCopilotSessionPinned.mockResolvedValue(sessionPayload({ session_id: "old" }));
    const store = new CopilotStore();
    await store.listHistory("ws");

    await store.setSessionPinned("ws", "old", true);

    expect(mocks.setCopilotSessionPinned).toHaveBeenCalledWith("ws", "old", true);
    expect(store.sessions[0].id).toBe("old");
    expect(store.sessions[0].is_pinned).toBe(true);
  });

  it("deleteSession removes the chat from the list and re-reads the first page", async () => {
    mocks.getCopilotSessions
      .mockResolvedValueOnce({ sessions: [summary("a"), summary("b")], total: 2, hasMore: false })
      .mockResolvedValueOnce({ sessions: [summary("a")], total: 1, hasMore: false });
    mocks.deleteCopilotSession.mockResolvedValue(undefined);
    const store = new CopilotStore();
    await store.listHistory("ws");

    await store.deleteSession("ws", "b");

    expect(mocks.deleteCopilotSession).toHaveBeenCalledWith("ws", "b");
    expect(store.sessions.map((session) => session.id)).toEqual(["a"]);
    expect(store.historyTotal).toBe(1);
  });

  it("deleteSession puts the chat back when the server refuses", async () => {
    mocks.getCopilotSessions.mockResolvedValue({ sessions: [summary("a")], total: 1, hasMore: false });
    mocks.deleteCopilotSession.mockRejectedValue({ error: "no" });
    const store = new CopilotStore();
    await store.listHistory("ws");
    mocks.getCopilotSessions.mockClear();

    await store.deleteSession("ws", "a");

    expect(store.sessions.map((session) => session.id)).toEqual(["a"]);
    expect(store.historyTotal).toBe(1);
    expect(mocks.getCopilotSessions).not.toHaveBeenCalled();
  });

  it("deleting the open chat clears the panel's session", async () => {
    mocks.getCopilotSessions.mockResolvedValue({ sessions: [summary("a")], total: 1, hasMore: false });
    mocks.deleteCopilotSession.mockResolvedValue(undefined);
    const store = new CopilotStore();
    store.sessionId = "a";
    store.sessionVersion = 4;
    store.turns = [
      { id: "u", role: "user", content: "hello", state: "complete", actions: [], toolResults: [], steps: [] },
    ];
    await store.listHistory("ws");

    await store.deleteSession("ws", "a");

    expect(store.sessionId).toBeNull();
    expect(store.sessionVersion).toBe(0);
    expect(store.turns).toHaveLength(0);
  });
});

describe("window mode", () => {
  it("defaults to docked right before the preference loads", () => {
    const store = new CopilotStore();
    expect(store.mode).toBe("docked");
    expect(store.dockSide).toBe("right");
  });

  it("loadWindowSettings adopts the server preference", async () => {
    mocks.getUserCopilotSettings.mockResolvedValue({ mode: "floating", dock_side: "left" });
    const store = new CopilotStore();

    await store.loadWindowSettings();

    expect(store.mode).toBe("floating");
    expect(store.dockSide).toBe("left");
  });

  it("setMode persists and updates the mode", async () => {
    const store = new CopilotStore();
    await store.setMode("floating");

    expect(store.mode).toBe("floating");
    expect(mocks.updateUserCopilotSettings).toHaveBeenCalledWith({ mode: "floating" });
  });

  it("setDockSide persists and updates the side", async () => {
    const store = new CopilotStore();
    await store.setDockSide("left");

    expect(store.dockSide).toBe("left");
    expect(mocks.updateUserCopilotSettings).toHaveBeenCalledWith({ dock_side: "left" });
  });

  it("setChatProvider records the override without faking a turn", () => {
    const store = new CopilotStore();

    store.setChatProvider("p1");

    expect(store.chatProviderId).toBe("p1");
    expect(store.turns).toHaveLength(0);
  });

  it("setChatProvider(null) clears the override", () => {
    const store = new CopilotStore();
    store.setChatProvider("p1");

    store.setChatProvider(null);

    expect(store.chatProviderId).toBeNull();
  });

  it("send carries the picked provider id to the turn", async () => {
    mocks.startCopilotTurn.mockResolvedValueOnce({ turn_id: "t1" });
    const store = new CopilotStore();
    store.setChatProvider("p1");

    await store.send("ws", "hello");

    const data = (mocks.startCopilotTurn.mock.calls[0] as [string, unknown])[1] as { provider_id?: string };
    expect(data.provider_id).toBe("p1");
  });

  it("a new chat resets the override to the default", async () => {
    mocks.createCopilotSession.mockResolvedValue(sessionPayload({ session_id: "fresh", version: 0 }));
    const store = new CopilotStore();
    store.setChatProvider("p1");

    await store.newChat("ws");

    expect(store.chatProviderId).toBeNull();
  });

  it("loading a session restores the override from the last assistant turn", async () => {
    mocks.getCopilotSession.mockResolvedValue(
      sessionPayload({
        session_id: "s1",
        version: 1,
        messages: [
          { role: "user", content: "hello" },
          { role: "assistant", content: "hi", provider_id: "p1", model: "gpt-4o" },
        ],
      })
    );
    const store = new CopilotStore();

    await store.loadSession("ws");

    expect(store.chatProviderId).toBe("p1");
    expect(store.turns[1].model).toBe("gpt-4o");
    expect(store.turns[1].providerId).toBe("p1");
  });

  it("the done event sets the model and provider on the live turn", async () => {
    mocks.startCopilotTurn.mockResolvedValueOnce({ turn_id: "t1" });
    mocks.streamCopilotTurnEvents.mockImplementation(async (_slug, _turnId, handlers) => {
      handlers.onEvent({ type: "text_delta", text: "an answer" });
      handlers.onEvent({ type: "done", proposed: [], model: "gpt-4o", provider_id: "p1" });
    });
    const store = new CopilotStore();

    await store.send("ws", "hello");

    const assistant = store.turns[1];
    expect(assistant.model).toBe("gpt-4o");
    expect(assistant.providerId).toBe("p1");
  });

  it("the snapshot save carries the model and provider", async () => {
    mocks.startCopilotTurn.mockResolvedValueOnce({ turn_id: "t1" });
    mocks.streamCopilotTurnEvents.mockImplementation(async (_slug, _turnId, handlers) => {
      handlers.onEvent({ type: "text_delta", text: "an answer" });
      handlers.onEvent({ type: "done", proposed: [], model: "gpt-4o", provider_id: "p1" });
    });
    const store = new CopilotStore();

    await store.send("ws", "hello");
    await flush();

    const { messages } = mocks.saveCopilotSession.mock.calls.at(-1)![1] as {
      messages: { role: string; model?: string; provider_id?: string }[];
    };
    const assistant = messages.find((m) => m.role === "assistant");
    expect(assistant?.model).toBe("gpt-4o");
    expect(assistant?.provider_id).toBe("p1");
  });

  it("defaults alwaysShowDiffs to on before the preference loads", () => {
    const store = new CopilotStore();
    expect(store.alwaysShowDiffs).toBe(true);
  });

  it("loadWindowSettings adopts the server's always_show_diffs preference", async () => {
    mocks.getUserCopilotSettings.mockResolvedValue({ mode: "docked", dock_side: "right", always_show_diffs: false });
    const store = new CopilotStore();

    await store.loadWindowSettings();

    expect(store.alwaysShowDiffs).toBe(false);
  });

  it("setAlwaysShowDiffs persists and updates the preference", async () => {
    const store = new CopilotStore();
    await store.setAlwaysShowDiffs(false);

    expect(store.alwaysShowDiffs).toBe(false);
    expect(mocks.updateUserCopilotSettings).toHaveBeenCalledWith({ always_show_diffs: false });
  });

  it("minimise closes the panel and keeps the conversation", async () => {
    mocks.startCopilotTurn.mockResolvedValueOnce({ turn_id: "t1" });
    const store = new CopilotStore();
    await store.send("ws", "hello");
    const turnsBefore = store.turns;

    store.minimise();

    expect(store.isOpen).toBe(false);
    expect(store.minimised).toBe(true);
    expect(store.turns).toBe(turnsBefore);
  });

  it("restore reopens from the launcher", () => {
    const store = new CopilotStore();
    store.minimise();
    store.restore();

    expect(store.isOpen).toBe(true);
    expect(store.minimised).toBe(false);
  });

  it("needsAttention is true when a card is waiting for approval", () => {
    const store = new CopilotStore();
    store.turns = [
      {
        id: "a",
        role: "assistant",
        content: "",
        state: "complete",
        actions: [{ id: "c", tool: "create_work_item", arguments: {}, description: "x", status: "waiting" }],
        toolResults: [],
        steps: [],
      },
    ];

    expect(store.needsAttention).toBe(true);
  });

  it("a turn finishing while minimised raises attention, cleared on open", async () => {
    mocks.startCopilotTurn.mockResolvedValueOnce({ turn_id: "t1" });
    const store = new CopilotStore();
    await store.send("ws", "hello"); // finishes with the panel open
    expect(store.needsAttention).toBe(false);

    mocks.startCopilotTurn.mockResolvedValueOnce({ turn_id: "t1" });
    store.minimise();
    await store.send("ws", "another"); // finishes while minimised
    expect(store.needsAttention).toBe(true);

    store.restore();
    expect(store.needsAttention).toBe(false);
  });

  it("docked width clamps to its bounds", () => {
    const store = new CopilotStore();
    store.setDockedWidth(1000);
    expect(store.dockedWidth).toBe(720);
    store.setDockedWidth(100);
    expect(store.dockedWidth).toBe(380);
  });
});

describe("rating a message", () => {
  it("records a thumbs-up and re-sending the same rating clears it", async () => {
    mocks.streamCopilotTurnEvents.mockImplementation(async (_slug, _turnId, handlers) => {
      handlers.onEvent({ type: "text_delta", text: "an answer" });
      handlers.onEvent({ type: "done" });
    });
    const store = new CopilotStore();
    await store.send("ws", "hello");
    await flush();
    const assistantId = store.turns[1].id;

    await store.rateMessage("ws", assistantId, "up");
    expect(store.turns[1].feedback).toEqual({ rating: "up" });
    expect(mocks.submitCopilotFeedback).toHaveBeenCalledWith(
      "ws",
      expect.objectContaining({ message_id: assistantId, rating: "up" })
    );

    // The server treats a repeat of the same rating as a clear (rating: null).
    mocks.submitCopilotFeedback.mockResolvedValueOnce({
      id: null,
      message_id: assistantId,
      rating: null,
      session_id: "s1",
    });
    await store.rateMessage("ws", assistantId, "up");
    expect(store.turns[1].feedback).toBeUndefined();
  });

  it("does not rate a user turn", async () => {
    mocks.streamCopilotTurnEvents.mockImplementation(async (_slug, _turnId, handlers) => {
      handlers.onEvent({ type: "done" });
    });
    const store = new CopilotStore();
    await store.send("ws", "hello");
    await flush();

    await store.rateMessage("ws", store.turns[0].id, "up");
    expect(mocks.submitCopilotFeedback).not.toHaveBeenCalled();
  });
});

describe("per-proposal edit-form state", () => {
  it("keeps each card's open state and draft independent by proposal id", () => {
    const store = new CopilotStore();

    store.setEditFormExpanded("a1", true);
    store.setEditFormDraft("a1", { priority: "urgent" });
    store.setEditFormDraft("a2", { priority: "low" });

    expect(store.editForms.a1).toEqual({ expanded: true, draft: { priority: "urgent" } });
    expect(store.editForms.a2).toEqual({ expanded: false, draft: { priority: "low" } });
  });

  it("clears the edit-form state when the chat resets", () => {
    const store = new CopilotStore();
    store.setEditFormExpanded("a1", true);
    store.setEditFormDraft("a1", { priority: "urgent" });
    expect(Object.keys(store.editForms)).toHaveLength(1);

    store.reset();

    expect(Object.keys(store.editForms)).toHaveLength(0);
  });
});

describe("inline surface switches", () => {
  const allOn = {
    richResults: true,
    sources: true,
    insertIntoPage: true,
    inlineEntries: true,
    comments: true,
    createForm: true,
    intake: true,
    chatSlash: true,
  };

  it("defaults every surface on before the settings load", () => {
    const store = new CopilotStore();
    expect(store.surfaces).toEqual(allOn);
    expect(store.surfaceOverrides).toEqual(allOn);
  });

  it("reads the app-native answer switches from the settings API", async () => {
    mocks.getUserCopilotSettings.mockResolvedValue({
      mode: "docked",
      dock_side: "right",
      rich_results_enabled: false,
      sources_workspace_enabled: false,
      insert_into_page_enabled: false,
    });
    const store = new CopilotStore();

    await store.loadWindowSettings();

    // The person turned cards and charts off, and Insert into page; the admin
    // closed Sources for the whole workspace.
    expect(store.surfaces.richResults).toBe(false);
    expect(store.surfaces.sources).toBe(false);
    expect(store.surfaces.insertIntoPage).toBe(false);
    // A missing field still means "never set", so it stays on.
    expect(store.surfaces.richResults).toBe(false);
    expect(store.surfaceOverrides.sources).toBe(true);
  });

  it("reads the inline entry-point switch from the temporary settings fields (card 52 replaces them)", async () => {
    mocks.getUserCopilotSettings.mockResolvedValue({
      mode: "docked",
      dock_side: "right",
      inline_entries_workspace_enabled: true,
      inline_entries_enabled: false,
    });
    const store = new CopilotStore();

    await store.loadWindowSettings();

    // The person switched the entry points off; everything else stays on.
    expect(store.surfaces.inlineEntries).toBe(false);
    expect(store.surfaces.richResults).toBe(true);
    expect(store.surfaceOverrides.inlineEntries).toBe(false);
  });

  it("a workspace admin can close the inline entry points for everyone", async () => {
    mocks.getUserCopilotSettings.mockResolvedValue({
      mode: "docked",
      dock_side: "right",
      inline_entries_workspace_enabled: false,
      inline_entries_enabled: true,
    });
    const store = new CopilotStore();

    await store.loadWindowSettings();

    expect(store.surfaces.inlineEntries).toBe(false);
    expect(store.surfaceOverrides.inlineEntries).toBe(true);
  });

  it("setSurfaceEnabled writes the app-native switch under its own settings key", async () => {
    mocks.updateUserCopilotSettings.mockImplementationOnce(async (data) => ({
      mode: "docked",
      dock_side: "right",
      sources_enabled: data.sources_enabled,
    }));
    const store = new CopilotStore();

    await store.setSurfaceEnabled("sources", false);

    expect(mocks.updateUserCopilotSettings).toHaveBeenCalledWith({ sources_enabled: false });
    expect(store.surfaces.sources).toBe(false);
  });

  it("loadWindowSettings reads the effective state: workspace allow AND the person's switch", async () => {
    mocks.getUserCopilotSettings.mockResolvedValue({
      mode: "docked",
      dock_side: "right",
      rich_results_workspace_enabled: true,
      rich_results_enabled: false,
      sources_workspace_enabled: false,
      sources_enabled: true,
    });
    const store = new CopilotStore();

    await store.loadWindowSettings();

    // The person turned cards off; the admin turned Sources off for all.
    expect(store.surfaces).toEqual({ ...allOn, richResults: false, sources: false });
    // The admin view still sees the person's own stored switch.
    expect(store.surfaceOverrides).toEqual({ ...allOn, richResults: false, sources: true });
  });

  it("a person's off wins over a workspace that allows the surface", async () => {
    mocks.getUserCopilotSettings.mockResolvedValue({
      mode: "docked",
      dock_side: "right",
      insert_into_page_workspace_enabled: true,
      insert_into_page_enabled: false,
    });
    const store = new CopilotStore();
    await store.loadWindowSettings();
    expect(store.surfaces.insertIntoPage).toBe(false);
  });

  it("setSurfaceEnabled persists the person's switch and reconciles the effective state", async () => {
    mocks.updateUserCopilotSettings.mockImplementationOnce(async (data) => ({
      mode: "docked",
      dock_side: "right",
      rich_results_enabled: data.rich_results_enabled,
      rich_results_workspace_enabled: true,
    }));
    const store = new CopilotStore();

    await store.setSurfaceEnabled("richResults", false);

    expect(mocks.updateUserCopilotSettings).toHaveBeenCalledWith({ rich_results_enabled: false });
    expect(store.surfaces.richResults).toBe(false);
    expect(store.surfaceOverrides.richResults).toBe(false);
  });

  it("setSurfaceEnabled reverts when the save fails, so it never fakes success", async () => {
    mocks.updateUserCopilotSettings.mockRejectedValueOnce({ error: "nope" });
    const store = new CopilotStore();

    await store.setSurfaceEnabled("richResults", false);

    expect(store.surfaces.richResults).toBe(true);
    expect(store.surfaceOverrides.richResults).toBe(true);
  });

  it("setSurfaceWorkspaceEnabled persists the admin switch and closes the surface", async () => {
    mocks.updateUserCopilotSettings.mockImplementationOnce(async (data) => ({
      mode: "docked",
      dock_side: "right",
      sources_workspace_enabled: data.sources_workspace_enabled,
      sources_enabled: true,
    }));
    const store = new CopilotStore();

    await store.setSurfaceWorkspaceEnabled("sources", false);

    expect(mocks.updateUserCopilotSettings).toHaveBeenCalledWith({ sources_workspace_enabled: false });
    expect(store.surfaces.sources).toBe(false);
  });

  it("a workspace that allows a surface does not force a person's off back on", async () => {
    const store = new CopilotStore();
    store.surfaceOverrides = { ...store.surfaceOverrides, insertIntoPage: false };
    mocks.updateUserCopilotSettings.mockImplementationOnce(async (data) => ({
      mode: "docked",
      dock_side: "right",
      insert_into_page_workspace_enabled: data.insert_into_page_workspace_enabled,
      insert_into_page_enabled: false,
    }));

    await store.setSurfaceWorkspaceEnabled("insertIntoPage", true);

    expect(store.surfaces.insertIntoPage).toBe(false);
  });
});

/** A turn built by a test, complete enough for the store's history reads. */
const turn = (id: string, role: "user" | "assistant", content: string, extra: Record<string, unknown> = {}) => ({
  id,
  role,
  content,
  state: "complete" as const,
  actions: [],
  toolResults: [],
  steps: [],
  ...extra,
});

describe("regenerate", () => {
  it("reruns the answer in place with the conversation before it", async () => {
    const store = new CopilotStore();
    store.turns = [
      turn("u1", "user", "first question"),
      turn("a1", "assistant", "first answer"),
      turn("u2", "user", "second question"),
      turn("a2", "assistant", "second answer", { feedback: { rating: "up" } }),
    ];
    mocks.streamCopilotTurnEvents.mockImplementationOnce(async (_slug, _turnId, handlers) => {
      handlers.onEvent({ type: "text_delta", text: "a better answer" });
      handlers.onEvent({ type: "done" });
    });

    // The payload as it is sent, captured before the transcript settles.
    const sent: { messages: { content: string }[] }[] = [];
    mocks.startCopilotTurn.mockImplementationOnce(async (_slug: string, data: unknown) => {
      sent.push(JSON.parse(JSON.stringify(data)) as { messages: { content: string }[] });
      return { turn_id: "t1" };
    });

    await store.regenerate("ws", "a2");

    // The answer is replaced in place: same turn, new content, transcript intact.
    expect(store.turns).toHaveLength(4);
    expect(store.turns[3].id).toBe("a2");
    expect(store.turns[3].content).toBe("a better answer");
    // A fresh answer loses the old rating: it was not rated.
    expect(store.turns[3].feedback).toBeUndefined();
    // The model sees the conversation up to the regenerated question only: the
    // replaced answer is not fed back as if it were history.
    expect(sent[0]?.messages.map((message) => message.content)).toEqual(["first question", "first answer"]);
  });

  it("replays the screen context the question was asked with", async () => {
    const store = new CopilotStore();
    store.turns = [
      turn("u0", "user", "hello"),
      turn("a0", "assistant", "hi"),
      turn("u1", "user", "what is open?"),
      turn("a1", "assistant", "three items"),
    ];

    await store.regenerate("ws", "a1");

    const data = (mocks.startCopilotTurn.mock.calls.at(-1) as [string, unknown])[1] as { context?: unknown };
    expect("context" in data).toBe(true);
  });

  it("ignores an answer that has not settled", async () => {
    const store = new CopilotStore();
    store.turns = [turn("u1", "user", "hello"), { ...turn("a1", "assistant", ""), state: "streaming" }];

    await store.regenerate("ws", "a1");

    expect(mocks.startCopilotTurn).not.toHaveBeenCalled();
  });
});

describe("edit and resend", () => {
  it("rewrites the message and truncates everything after it", async () => {
    const store = new CopilotStore();
    store.turns = [
      turn("u1", "user", "hello"),
      turn("a1", "assistant", "hi there"),
      turn("u2", "user", "second"),
      turn("a2", "assistant", "second answer"),
    ];
    mocks.streamCopilotTurnEvents.mockImplementationOnce(async (_slug, _turnId, handlers) => {
      handlers.onEvent({ type: "text_delta", text: "hi after editing" });
      handlers.onEvent({ type: "done" });
    });

    await store.editAndResend("ws", "u1", "hello, edited");

    expect(store.turns).toHaveLength(2);
    expect(store.turns[0].id).toBe("u1");
    expect(store.turns[0].content).toBe("hello, edited");
    expect(store.turns[1].content).toBe("hi after editing");
    // Nothing from the dropped tail reaches the model.
    const data = (mocks.startCopilotTurn.mock.calls.at(-1) as [string, unknown])[1] as { messages: unknown[] };
    expect(JSON.stringify(data.messages)).not.toContain("second");
    expect(JSON.stringify(data.messages)).toContain("hello, edited");
  });

  it("keeps the history before the edited message", async () => {
    const store = new CopilotStore();
    store.turns = [
      turn("u1", "user", "first"),
      turn("a1", "assistant", "first answer"),
      turn("u2", "user", "second"),
      turn("a2", "assistant", "second answer"),
    ];

    await store.editAndResend("ws", "u2", "second, edited");

    const data = (mocks.startCopilotTurn.mock.calls.at(-1) as [string, unknown])[1] as {
      messages: { content: string }[];
    };
    expect(data.messages.map((message) => message.content)).toEqual(["first", "first answer", "second, edited"]);
  });

  it("does nothing for an empty edit or a message that is not the user's", async () => {
    const store = new CopilotStore();
    store.turns = [turn("u1", "user", "hello"), turn("a1", "assistant", "hi")];

    await store.editAndResend("ws", "u1", "   ");
    await store.editAndResend("ws", "a1", "hi there");

    expect(mocks.startCopilotTurn).not.toHaveBeenCalled();
    expect(store.turns[0].content).toBe("hello");
  });
});

describe("follow-up suggestions", () => {
  it("attaches two or three follow-ups when an answer settles", async () => {
    mocks.streamCopilotTurnEvents.mockImplementation(async (_slug, _turnId, handlers) => {
      handlers.onEvent({ type: "text_delta", text: "Done." });
      handlers.onEvent({ type: "done" });
    });
    const store = new CopilotStore();

    await store.send("ws", "hello");

    const followUps = store.turns[1].followUps ?? [];
    expect(followUps.length).toBeGreaterThanOrEqual(2);
    expect(followUps.length).toBeLessThanOrEqual(3);
  });

  it("offers none on a stopped turn", async () => {
    mocks.streamCopilotTurnEvents.mockImplementation(async (_slug, _turnId, handlers) => {
      handlers.onEvent({ type: "text_delta", text: "partial" });
      handlers.onEvent({ type: "stopped" });
    });
    const store = new CopilotStore();

    await store.send("ws", "hello");

    expect(store.turns[1].followUps).toBeUndefined();
  });

  it("a new question retires the previous answer's follow-ups", async () => {
    // Fresh per settle, so a dropped implementation from an earlier test can
    // never leave this turn streaming (which would retire the wrong answer).
    mocks.streamCopilotTurnEvents.mockImplementation(async (_slug, _turnId, handlers) => {
      handlers.onEvent({ type: "text_delta", text: "an answer" });
      handlers.onEvent({ type: "done" });
    });
    const store = new CopilotStore();

    await store.send("ws", "first");
    expect(store.turns[1].followUps?.length).toBeGreaterThan(0);
    await store.send("ws", "second");

    expect(store.turns[1].followUps).toBeUndefined();
    expect(store.turns[3].followUps?.length).toBeGreaterThan(0);
  });

  it("uses the translator the panel registers", async () => {
    mocks.streamCopilotTurnEvents.mockImplementation(async (_slug, _turnId, handlers) => {
      handlers.onEvent({ type: "text_delta", text: "Done." });
      handlers.onEvent({ type: "done" });
    });
    const store = new CopilotStore();
    store.setTranslator((key) => `translated:${key}`);

    await store.send("ws", "hello");

    expect(
      store.turns[1].followUps?.every((suggestion) => suggestion.startsWith("translated:copilot.follow_ups."))
    ).toBe(true);
  });
});

describe("live thinking and streaming text", () => {
  it("bumps streamTick on every text delta so the answer re-paints per token", async () => {
    // ``turns`` is observable.ref and a delta mutates turn.content in place, so
    // the tick is the only thing that tells the panel to re-render. Each delta
    // must move it, or the answer would appear in one lump when the turn ends.
    const store = new CopilotStore();
    const ticks: number[] = [];
    mocks.streamCopilotTurnEvents.mockImplementationOnce(async (_slug, _turnId, handlers) => {
      for (const text of ["one ", "two ", "three"]) {
        handlers.onEvent({ type: "text_delta", text });
        ticks.push(store.streamTick);
      }
      handlers.onEvent({ type: "done" });
    });

    await store.send("ws", "hello");

    expect(store.turns[1].content).toBe("one two three");
    expect(ticks[1]).toBeGreaterThan(ticks[0]);
    expect(ticks[2]).toBeGreaterThan(ticks[1]);
  });

  it("keeps thoughts and steps in one timeline, in the order they happened", async () => {
    mocks.streamCopilotTurnEvents.mockImplementationOnce(async (_slug, _turnId, handlers) => {
      handlers.onEvent({ type: "reasoning_delta", text: "The user wants " });
      handlers.onEvent({ type: "reasoning_delta", text: "the four items linked." });
      handlers.onEvent({ type: "tool_result", tool: "list_projects", result: {}, id: "c1", arguments: {} });
      handlers.onEvent({ type: "reasoning_delta", text: "Now I can answer." });
      handlers.onEvent({ type: "text_delta", text: "All four are linked." });
      handlers.onEvent({ type: "done" });
    });
    const store = new CopilotStore();

    await store.send("ws", "link my four tasks");

    const parts = store.turns[1].parts ?? [];
    expect(parts.map((part) => part.kind)).toEqual(["thought", "step", "thought"]);
    // A thought streams in pieces and stays one entry.
    expect(parts[0].text).toBe("The user wants the four items linked.");
    expect(parts[2].text).toBe("Now I can answer.");
    // The thinking never leaks into the saved answer.
    expect(store.turns[1].content).toBe("All four are linked.");
  });

  it("records how long a finished thought ran", async () => {
    mocks.streamCopilotTurnEvents.mockImplementationOnce(async (_slug, _turnId, handlers) => {
      handlers.onEvent({ type: "reasoning_delta", text: "Working it out." });
      handlers.onEvent({ type: "reasoning_done", seconds: 12 });
      handlers.onEvent({ type: "text_delta", text: "Done." });
      handlers.onEvent({ type: "done" });
    });
    const store = new CopilotStore();

    await store.send("ws", "hello");

    expect((store.turns[1].parts ?? [])[0]).toMatchObject({ kind: "thought", seconds: 12 });
  });

  it("restores a saved turn's thinking timeline on reload", async () => {
    mocks.getCopilotSession.mockResolvedValue(
      sessionPayload({
        messages: [
          { role: "user", content: "hello" },
          {
            role: "assistant",
            content: "hi",
            thinking: [
              { kind: "thought", text: "why", seconds: 3 },
              { kind: "step", text: "Reading OWNIT-1" },
            ],
          },
        ],
      })
    );
    const store = new CopilotStore();

    await store.loadSession("ws");

    expect(
      store.turns[1].parts?.map((p) => ({ kind: p.kind, text: p.text, seconds: p.seconds, internal: p.internal }))
    ).toEqual([
      { kind: "thought", text: "why", seconds: 3, internal: false },
      { kind: "step", text: "Reading OWNIT-1", seconds: undefined, internal: false },
    ]);
  });

  it("keeps consecutive steps as separate parts, never one glued line", async () => {
    mocks.streamCopilotTurnEvents.mockImplementationOnce(async (_slug, _turnId, handlers) => {
      handlers.onEvent({ type: "step", text: 'Searching work items for "L1/M1 Tenancy"', call_id: "c1" });
      handlers.onEvent({ type: "step", text: "Reading the module “Tenancy”", call_id: "c2" });
      handlers.onEvent({ type: "done" });
    });
    const store = new CopilotStore();

    await store.send("ws", "find the tenancy module");

    const parts = store.turns[1].parts ?? [];
    expect(parts.map((part) => part.text)).toEqual([
      'Searching work items for "L1/M1 Tenancy"',
      "Reading the module “Tenancy”",
    ]);
  });

  it("files a result onto the line that names its call, in the real order (line first)", async () => {
    // The server sends the specific line before the read runs and the result
    // after it, so the result must land on that line rather than add a second,
    // generic "Looking something up" beneath it.
    mocks.streamCopilotTurnEvents.mockImplementationOnce(async (_slug, _turnId, handlers) => {
      handlers.onEvent({ type: "step", text: 'Reading vault file "Ownit"', call_id: "c1" });
      handlers.onEvent({
        type: "tool_result",
        tool: "vault_read_file",
        result: { name: "Ownit", content: "hello" },
        id: "c1",
        arguments: { path_id: "p1" },
      });
      handlers.onEvent({ type: "done" });
    });
    const store = new CopilotStore();

    await store.send("ws", "read the Ownit file");

    const parts = store.turns[1].parts ?? [];
    expect(parts).toHaveLength(1);
    expect(parts[0].text).toBe('Reading vault file "Ownit"');
    // The line keeps what it ran, so the panel can open it.
    expect(parts[0].callId).toBe("c1");
    expect(parts[0].tool).toBe("vault_read_file");
    expect(parts[0].result).toEqual({ name: "Ownit", content: "hello" });
  });

  it("renders one timeline whether events arrive out of order, or twice", async () => {
    // A resume after a dropped connection replays events from ``last_id``; a
    // stale cursor can re-deliver an event (duplicate) or two ids arrive out of
    // order. The timeline must be identical either way: deduped and ordered by seq.
    const ordered = [
      { seq: "1", type: "step", text: "Listing projects", call_id: "c1" },
      { seq: "2", type: "step", text: "Listing modules", call_id: "c2" },
      { seq: "3", type: "step", text: "Listing pages", call_id: "c3" },
    ];
    const run = async () => {
      const s = new CopilotStore();
      mocks.streamCopilotTurnEvents.mockImplementationOnce(async (_slug, _turnId, handlers) => {
        // Delivered out of order and with a duplicate of the first.
        for (const ev of [ordered[2], ordered[0], ordered[1], ordered[0]]) handlers.onEvent(ev);
        handlers.onEvent({ type: "done" });
      });
      await s.send("ws", "walk me through it");
      return (s.turns[1].parts ?? []).map((p) => p.text);
    };

    const afterDrop = await run();
    // Dedup + sort by seq yield three distinct lines in order — no fourth from
    // the replayed first event, and no reordering.
    expect(afterDrop).toEqual(["Listing projects", "Listing modules", "Listing pages"]);
  });

  it("replaces a call's generic placeholder with the server's line for it, once", async () => {
    mocks.streamCopilotTurnEvents.mockImplementationOnce(async (_slug, _turnId, handlers) => {
      handlers.onEvent({ type: "tool_result", tool: "search_work_items", result: {}, id: "c1", arguments: {} });
      handlers.onEvent({ type: "step", text: 'Searching work items for "L1/M1 Tenancy"', call_id: "c1" });
      handlers.onEvent({ type: "done" });
    });
    const store = new CopilotStore();

    await store.send("ws", "find the tenancy module");

    const parts = store.turns[1].parts ?? [];
    expect(parts).toHaveLength(1);
    expect(parts[0].text).toBe('Searching work items for "L1/M1 Tenancy"');
    // The turn's step list agrees while it works ("done" clears it); anything
    // else reading ``steps`` therefore shows one line, never two.
    expect(store.turns[1].steps).toEqual([]);
  });

  it("replaces the most recent placeholder when the server sends no call id", async () => {
    mocks.streamCopilotTurnEvents.mockImplementationOnce(async (_slug, _turnId, handlers) => {
      handlers.onEvent({ type: "tool_result", tool: "get_work_item", result: {}, id: "c1", arguments: {} });
      handlers.onEvent({ type: "step", text: "Reading OWNIT-12" });
      handlers.onEvent({ type: "done" });
    });
    const store = new CopilotStore();

    await store.send("ws", "show OWNIT-12");

    expect((store.turns[1].parts ?? []).map((part) => part.text)).toEqual(["Reading OWNIT-12"]);
  });

  it("keeps a result's own line when the server sends no step for it", async () => {
    mocks.streamCopilotTurnEvents.mockImplementationOnce(async (_slug, _turnId, handlers) => {
      handlers.onEvent({ type: "tool_result", tool: "get_work_item", result: {}, id: "c1", arguments: {} });
      handlers.onEvent({ type: "done" });
    });
    const store = new CopilotStore();

    await store.send("ws", "show OWNIT-12");

    const parts = store.turns[1].parts ?? [];
    expect(parts).toHaveLength(1);
    expect(parts[0].kind).toBe("step");
    expect(parts[0].text).not.toBe("");
  });

  it("saved/reloaded timeline keeps separate steps", async () => {
    mocks.getCopilotSession.mockResolvedValue(
      sessionPayload({
        messages: [
          { role: "user", content: "hello" },
          {
            role: "assistant",
            content: "hi",
            thinking: [
              { kind: "step", text: "Reading OWNIT-1" },
              { kind: "step", text: "Reading OWNIT-2" },
            ],
          },
        ],
      })
    );
    const store = new CopilotStore();

    await store.loadSession("ws");

    expect((store.turns[1].parts ?? []).map((part) => part.text)).toEqual(["Reading OWNIT-1", "Reading OWNIT-2"]);
  });
});
