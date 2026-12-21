/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@plane/i18n", async () => await import("./test-i18n").then((module) => module.default));

// The panel talks to the copilot through the real store, which talks to the
// backend through a service; the service is stubbed so streaming is
// deterministic and the persistence queue can be flushed synchronously.
const service = vi.hoisted(() => ({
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
  getUserCopilotSettings: vi.fn(),
  updateUserCopilotSettings: vi.fn(),
  submitCopilotFeedback: vi.fn(),
}));

vi.mock("@plane/services", async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>();
  return {
    ...actual,
    AICopilotService: class {
      startCopilotTurn = service.startCopilotTurn;
      streamCopilotTurnEvents = service.streamCopilotTurnEvents;
      cancelCopilotTurn = service.cancelCopilotTurn;
      resumeCopilotTurn = service.resumeCopilotTurn;
      reproposeProposal = service.reproposeProposal;
      saveCopilotSession = service.saveCopilotSession;
      getCopilotSession = service.getCopilotSession;
      createCopilotSession = service.createCopilotSession;
      getCopilotSessions = service.getCopilotSessions;
      setCopilotSessionArchived = service.setCopilotSessionArchived;
      getUserCopilotSettings = service.getUserCopilotSettings;
      updateUserCopilotSettings = service.updateUserCopilotSettings;
      submitCopilotFeedback = service.submitCopilotFeedback;
    },
  };
});

// Real MobX store behind the panel hook, so send/stream runs the actual logic.
import { CopilotStore } from "@/store/copilot.store";
import { CopilotContextStore } from "@/store/copilot-context.store";

const store = new CopilotStore();
const contextStore = new CopilotContextStore();

vi.mock("@/hooks/store/use-copilot", () => ({ useCopilot: () => store }));
vi.mock("@/hooks/store/use-copilot-context", () => ({ useCopilotContextStore: () => contextStore }));
vi.mock("@/hooks/use-ai-status", () => ({
  useAIStatus: () => ({ isLoading: false, isAIConfigured: true, isPersonalProviderConfigured: true, providerCount: 1 }),
}));
vi.mock("@/hooks/store/user", () => ({
  useUserPermissions: () => ({ allowPermissions: () => true }),
}));
vi.mock("@/hooks/store/use-project", () => ({
  useProject: () => ({ workspaceProjectIds: [], projectMap: {} }),
}));
vi.mock("@/hooks/store/use-router-params", () => ({ useRouterParams: () => ({ projectId: undefined }) }));
vi.mock("@/hooks/store/use-member", () => ({
  useMember: () => ({
    getUserDetails: () => undefined,
    project: { getProjectMemberIds: () => [], fetchProjectMembers: vi.fn() },
  }),
}));
vi.mock("@/hooks/store/use-module", () => ({
  useModule: () => ({ fetchModules: vi.fn(), getProjectModuleIds: () => [], getModuleNameById: (id: string) => id }),
}));
vi.mock("@/hooks/store/use-project-state", () => ({
  useProjectState: () => ({ fetchProjectStates: vi.fn(), getProjectStates: () => [] }),
}));
vi.mock("@/app/build-info", () => ({ BUILD_LABEL: "build-test" }));
// The markdown renderer pulls the editor stack; a text stand-in keeps the test
// focused on the panel's own behaviour.
vi.mock("../copilot-markdown", () => ({
  CopilotMarkdown: ({ content }: { content: string }) => <span data-testid="copilot-answer">{content}</span>,
}));

import { CopilotPanel } from "../copilot-panel";

const flush = () => new Promise<void>((resolve) => setTimeout(resolve, 0));

const renderPanel = () => render(<CopilotPanel workspaceSlug="acme" />);

beforeEach(async () => {
  vi.clearAllMocks();
  service.startCopilotTurn.mockResolvedValue({ turn_id: "t1" });
  service.streamCopilotTurnEvents.mockResolvedValue(undefined);
  const emptySession = {
    session_id: "s1",
    title: "",
    version: 1,
    is_archived: false,
    messages: [],
    attachments: [],
  };
  service.saveCopilotSession.mockResolvedValue(emptySession);
  service.getCopilotSession.mockResolvedValue(emptySession);
  store.isOpen = true;
  store.minimised = false;
  store.turns = [];
  store.isStreaming = false;
  store.isApplyingDecision = false;
  store.sessionId = null;
  store.sessionVersion = 0;
  store.sessionLoadError = null;
  store.historyLoadError = null;
  store.isLoadingSession = false;
  store.isLoadingHistory = false;
});

describe("CopilotPanel send and stream", () => {
  it("sends the typed message and streams the answer into the transcript", async () => {
    const user = userEvent.setup();
    service.streamCopilotTurnEvents.mockImplementation(async (_slug, _turnId, handlers) => {
      handlers.onEvent({ type: "text_delta", text: "Here is " });
      handlers.onEvent({ type: "text_delta", text: "the answer" });
      handlers.onEvent({ type: "done" });
    });

    renderPanel();

    const input = screen.getByPlaceholderText("Ask the copilot, paste text, or drop a file…");
    await user.type(input, "What is open?");
    await user.click(screen.getByRole("button", { name: "Send" }));

    expect(service.startCopilotTurn).toHaveBeenCalledTimes(1);
    const data = (service.startCopilotTurn.mock.calls[0] as [string, unknown])[1] as { messages: unknown[] };
    expect(JSON.stringify(data.messages)).toContain("What is open?");

    await waitFor(() => expect(screen.getByTestId("copilot-answer").textContent).toBe("Here is the answer"));
    // A settled answer keeps the activity dots out of the transcript.
    expect(store.turns[1].state).toBe("complete");
    expect(store.turns[1].steps).toHaveLength(0);
  });

  it("shows the Stopped note when the user stops the turn", async () => {
    const user = userEvent.setup();
    service.streamCopilotTurnEvents.mockImplementation(async (_slug, _turnId, handlers) => {
      handlers.onEvent({ type: "text_delta", text: "partial" });
      handlers.onEvent({ type: "stopped" });
    });

    renderPanel();
    await user.type(screen.getByPlaceholderText("Ask the copilot, paste text, or drop a file…"), "hello");
    await user.click(screen.getByRole("button", { name: "Send" }));

    await waitFor(() => expect(screen.getByText("Stopped.")).toBeTruthy());
    expect(store.turns[1].state).toBe("stopped");
    // A stopped answer is not a finished one: no thumbs to rate it with.
    expect(screen.queryByLabelText("Mark as helpful")).toBeNull();
  });

  it("renders a skeleton while the session loads and an error when it fails", async () => {
    store.isLoadingSession = true;
    const { rerender } = renderPanel();
    expect(screen.getByTestId("copilot-session-skeleton")).toBeTruthy();

    // A failed load surfaces the error instead of a silently empty chat.
    store.isLoadingSession = false;
    store.sessionLoadError = "The copilot could not load this conversation.";
    rerender(<CopilotPanel workspaceSlug="acme" />);
    expect(screen.getByTestId("copilot-session-error")).toBeTruthy();

    store.sessionLoadError = null;
    rerender(<CopilotPanel workspaceSlug="acme" />);
    expect(screen.queryByTestId("copilot-session-error")).toBeNull();
  });

  it("disables Send while a turn is streaming and offers Stop instead", async () => {
    let resolveStream: (() => void) | undefined;
    service.streamCopilotTurnEvents.mockImplementation(
      async () =>
        new Promise<void>((resolve) => {
          resolveStream = resolve;
        })
    );

    const user = userEvent.setup();
    renderPanel();
    await user.type(screen.getByPlaceholderText("Ask the copilot, paste text, or drop a file…"), "hello");
    await user.click(screen.getByRole("button", { name: "Send" }));
    await flush();

    expect(screen.getByRole("button", { name: "Stop" })).toBeTruthy();
    expect(screen.getByText("Working…")).toBeTruthy();

    resolveStream?.();
    await waitFor(() => expect(screen.getByRole("button", { name: "Send" })).toBeTruthy());
  });

  it("sends the screen context and clears the one-shot selections after a send", async () => {
    const user = userEvent.setup();
    contextStore.register({ type: "work_item", id: "wi-1", title: "Login", summary: { identifier: "OWNIT-12" } });
    contextStore.setTextSelection("fix this line");

    renderPanel();
    await user.type(screen.getByPlaceholderText("Ask the copilot, paste text, or drop a file…"), "explain");
    await user.click(screen.getByRole("button", { name: "Send" }));

    const data = (service.startCopilotTurn.mock.calls[0] as [string, unknown])[1] as {
      context: { screen: { type: string }[] };
    };
    expect(data.context.screen.map((item) => item.type)).toEqual(["text_selection", "work_item"]);
    // One-shot context is dropped once used.
    expect(contextStore.textSelection).toBe("");
  });

  it("retries with the persisted context after a reload", async () => {
    const user = userEvent.setup();
    service.streamCopilotTurnEvents.mockImplementation(async (_slug, _turnId, handlers) => {
      handlers.onEvent({ type: "error", message: "boom" });
    });

    renderPanel();
    contextStore.register({ type: "work_item", id: "wi-1", title: "Login", summary: { identifier: "OWNIT-12" } });
    await user.type(screen.getByPlaceholderText("Ask the copilot, paste text, or drop a file…"), "explain");
    await user.click(screen.getByRole("button", { name: "Send" }));
    await flush();

    // A reload starts from a fresh store: the transcript comes back from the
    // server and the last context is restored from its per-workspace slot.
    const reloaded = new CopilotStore();
    await reloaded.loadSession("acme");
    reloaded.turns.push({
      id: "assistant-9",
      role: "assistant",
      content: "",
      state: "error",
      error: "boom",
      actions: [],
      toolResults: [],
      steps: [],
    } as never);

    await reloaded.retry("acme", "assistant-9");

    const data = (service.startCopilotTurn.mock.calls.at(-1) as [string, unknown])[1] as {
      context?: { screen?: { type: string }[] };
    };
    expect(data.context?.screen?.map((item) => item.type)).toContain("work_item");
  });
});
