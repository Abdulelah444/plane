/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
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
  exportCopilotSession: vi.fn(),
  listProviders: vi.fn(),
  updateProvider: vi.fn(),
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
      exportCopilotSession = service.exportCopilotSession;
      listProviders = service.listProviders;
      updateProvider = service.updateProvider;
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
  // The launcher saves its spot per person; the signed-in user is whoever this says.
  useUser: () => ({ data: { id: "u-1" } }),
}));
vi.mock("@/hooks/store/use-project", () => ({
  useProject: () => ({
    workspaceProjectIds: [],
    projectMap: {},
    // The answer cards deep-link through the project store.
    getProjectById: (id?: string | null) => (id === "p1" ? { id: "p1" } : undefined),
    getProjectByIdentifier: () => undefined,
  }),
}));
vi.mock("@/hooks/store/use-issues", () => ({
  useIssues: () => ({
    issueMap: {},
    issues: { updateIssue: vi.fn() },
  }),
}));
vi.mock("@/hooks/store/use-page-store", () => ({
  EPageStoreType: { PROJECT: "PROJECT_PAGE" },
  usePageStore: () => ({ createPage: vi.fn() }),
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
  // The answer cards resolve a work item's live state through this store.
  useProjectState: () => ({
    fetchProjectStates: vi.fn(),
    getProjectStates: () => [],
    getStateById: () => undefined,
  }),
}));
vi.mock("@/app/build-info", () => ({ BUILD_LABEL: "build-test" }));
// The markdown renderer pulls the editor stack; a text stand-in keeps the test
// focused on the panel's own behaviour.
vi.mock("../copilot-markdown", () => ({
  CopilotMarkdown: ({ content }: { content: string }) => <span data-testid="copilot-answer-text">{content}</span>,
}));

import { CopilotPanel } from "../copilot-panel";

const flush = () => new Promise<void>((resolve) => setTimeout(resolve, 0));

// The panel's header links (and the answer cards) need a router in scope.
const renderPanel = () =>
  render(
    <MemoryRouter>
      <CopilotPanel workspaceSlug="acme" />
    </MemoryRouter>
  );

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
  service.exportCopilotSession.mockResolvedValue("# Copilot chat: test\n\n## 👤 User\n\nhi\n");
  service.listProviders.mockResolvedValue([]);
  service.updateProvider.mockResolvedValue({});
  service.submitCopilotFeedback.mockImplementation(async (_slug, data) => ({
    id: "f1",
    message_id: data.message_id,
    rating: data.rating,
    session_id: data.session_id ?? "s1",
  }));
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
  store.surfaces = {
    richResults: true,
    sources: true,
    insertIntoPage: true,
    inlineEntries: true,
    comments: true,
    createForm: true,
    intake: true,
    chatSlash: true,
  };
  store.surfaceOverrides = {
    richResults: true,
    sources: true,
    insertIntoPage: true,
    inlineEntries: true,
    comments: true,
    createForm: true,
    intake: true,
    chatSlash: true,
  };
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

    await waitFor(() => expect(screen.getByTestId("copilot-answer-text").textContent).toBe("Here is the answer"));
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
    rerender(
      <MemoryRouter>
        <CopilotPanel workspaceSlug="acme" />
      </MemoryRouter>
    );
    expect(screen.getByTestId("copilot-session-error")).toBeTruthy();

    store.sessionLoadError = null;
    rerender(
      <MemoryRouter>
        <CopilotPanel workspaceSlug="acme" />
      </MemoryRouter>
    );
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

const settledAnswer = (text = "Here is the answer") => {
  service.streamCopilotTurnEvents.mockImplementation(async (_slug, _turnId, handlers) => {
    handlers.onEvent({ type: "text_delta", text });
    handlers.onEvent({ type: "done" });
  });
};

const sendMessage = async (user: ReturnType<typeof userEvent.setup>, text: string) => {
  await user.type(screen.getByPlaceholderText("Ask the copilot, paste text, or drop a file…"), text);
  await user.click(screen.getByRole("button", { name: "Send" }));
  await waitFor(() => expect(store.turns.at(-1)?.state).toBe("complete"));
};

describe("CopilotPanel message actions", () => {
  it("offers Copy, Regenerate and both thumbs under a finished answer", async () => {
    const user = userEvent.setup();
    settledAnswer();
    renderPanel();
    await sendMessage(user, "What is open?");

    expect(screen.getByLabelText("Copy answer")).toBeTruthy();
    expect(screen.getByLabelText("Regenerate answer")).toBeTruthy();
    expect(screen.getByLabelText("Mark as helpful")).toBeTruthy();
    expect(screen.getByLabelText("Mark as not helpful")).toBeTruthy();
  });

  it("copies the answer to the clipboard and confirms it", async () => {
    const user = userEvent.setup();
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    settledAnswer("copy me");
    renderPanel();
    await sendMessage(user, "What is open?");

    await user.click(screen.getByLabelText("Copy answer"));

    expect(writeText).toHaveBeenCalledWith("copy me");
    await waitFor(() => expect(screen.getByLabelText("Copied")).toBeTruthy());
  });

  it("Regenerate reruns the answer in place", async () => {
    const user = userEvent.setup();
    settledAnswer("first take");
    renderPanel();
    await sendMessage(user, "What is open?");
    expect(service.startCopilotTurn).toHaveBeenCalledTimes(1);

    settledAnswer("second take");
    await user.click(screen.getByLabelText("Regenerate answer"));

    await waitFor(() => expect(screen.getByTestId("copilot-answer-text").textContent).toBe("second take"));
    expect(service.startCopilotTurn).toHaveBeenCalledTimes(2);
    expect(store.turns.filter((turn) => turn.role === "user")).toHaveLength(1);
  });

  it("thumbs rate the answer", async () => {
    const user = userEvent.setup();
    settledAnswer();
    renderPanel();
    await sendMessage(user, "What is open?");

    await user.click(screen.getByLabelText("Mark as helpful"));

    await waitFor(() => expect(store.turns[1].feedback?.rating).toBe("up"));
  });

  it("puts the app-native answer and Sources under a finished answer", async () => {
    const user = userEvent.setup();
    service.streamCopilotTurnEvents.mockImplementation(async (_slug, _turnId, handlers) => {
      handlers.onEvent({ type: "text_delta", text: "Two items are open." });
      handlers.onEvent({
        type: "tool_result",
        id: "r1",
        tool: "search_work_items",
        result: {
          work_items: [{ id: "i1", identifier: "OWNIT-12", name: "Rename the plan", priority: "high" }],
        },
        arguments: { project_id: "p1" },
      });
      handlers.onEvent({ type: "done" });
    });
    renderPanel();
    await sendMessage(user, "What is open?");

    // The card is app-native (state/assignee/priority), and the Sources list is
    // its own always-visible section under the answer.
    await waitFor(() => expect(screen.getByTestId("copilot-answer")).toBeTruthy());
    expect(screen.getByTestId("copilot-work-item-card").textContent).toContain("OWNIT-12");
    expect(screen.getByTestId("copilot-sources").textContent).toContain("OWNIT-12");
    expect(screen.getByTestId("copilot-save-as-page")).toBeTruthy();
  });

  it("names each looked-up call by its tool and its target, never a machine name", async () => {
    const user = userEvent.setup();
    service.streamCopilotTurnEvents.mockImplementation(async (_slug, _turnId, handlers) => {
      handlers.onEvent({ type: "text_delta", text: "Moved." });
      handlers.onEvent({
        type: "tool_result",
        id: "r1",
        tool: "move_work_items",
        result: { moved: 2 },
        arguments: { work_item_ids: ["7dad219a-6a4b-4b4c-9a1a-0d4e0e0d2f21", "b"] },
      });
      handlers.onEvent({
        type: "tool_result",
        id: "r2",
        tool: "read_page",
        result: { name: "Renewals" },
        arguments: {},
      });
      handlers.onEvent({ type: "done" });
    });
    renderPanel();
    await sendMessage(user, "Move them");

    const summary = screen.getByText("Looked up 2 things");
    const list = summary.closest("details")?.textContent ?? "";
    // The target the arguments name is shown, and no underscore or raw id is.
    expect(list).toContain("Moving work items: 2 work items");
    expect(list).toContain("Read page: page");
    expect(list).not.toContain("_");
    expect(list).not.toContain("7dad219a");
  });

  it("hides the cards and Sources when the person turns those surfaces off", async () => {
    const user = userEvent.setup();
    service.streamCopilotTurnEvents.mockImplementation(async (_slug, _turnId, handlers) => {
      handlers.onEvent({ type: "text_delta", text: "Two items are open." });
      handlers.onEvent({
        type: "tool_result",
        id: "r1",
        tool: "search_work_items",
        result: { work_items: [{ id: "i1", identifier: "OWNIT-12", name: "Rename the plan" }] },
        arguments: { project_id: "p1" },
      });
      handlers.onEvent({ type: "done" });
    });
    store.surfaces = { ...store.surfaces, richResults: false, sources: false };
    renderPanel();
    await sendMessage(user, "What is open?");

    await waitFor(() => expect(screen.queryByTestId("copilot-answer")).toBeNull());
    expect(screen.queryByTestId("copilot-work-item-card")).toBeNull();
    expect(screen.queryByTestId("copilot-sources")).toBeNull();
    // The answer text still arrives, as plain Markdown.
    expect(screen.getByTestId("copilot-answer-text").textContent).toContain("Two items are open.");
  });
});

describe("CopilotPanel chat export", () => {
  it("copies the whole saved chat to the clipboard and confirms it", async () => {
    const user = userEvent.setup();
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    store.sessionId = "s1";
    settledAnswer("an answer");
    renderPanel();
    await sendMessage(user, "What is open?");

    await user.click(screen.getByTestId("copilot-copy-chat"));

    // The transcript comes from the server's saved chat, not the painted turns.
    expect(service.exportCopilotSession).toHaveBeenCalledWith("acme", "s1");
    expect(service.exportCopilotSession).toHaveBeenCalledWith("acme", "s1");
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(expect.stringContaining("## 👤 User")));
    await waitFor(() => expect(screen.getByLabelText("Copied")).toBeTruthy());
  });

  it("downloads the transcript when the clipboard is blocked", async () => {
    const user = userEvent.setup();
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText: vi.fn().mockRejectedValue(new Error("denied")) },
      configurable: true,
    });
    const createObjectURL = vi.fn().mockReturnValue("blob:transcript");
    Object.defineProperty(URL, "createObjectURL", { value: createObjectURL, configurable: true });
    Object.defineProperty(URL, "revokeObjectURL", { value: vi.fn(), configurable: true });
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    store.sessionId = "s1";
    settledAnswer("an answer");
    renderPanel();
    await sendMessage(user, "What is open?");

    await user.click(screen.getByTestId("copilot-copy-chat"));

    await waitFor(() => expect(click).toHaveBeenCalled());
    expect(createObjectURL).toHaveBeenCalled();
    await waitFor(() => expect(screen.getByLabelText("Downloaded")).toBeTruthy());
    click.mockRestore();
  });

  it("offers no Copy chat before the chat has been saved", async () => {
    store.sessionId = null;
    renderPanel();
    await flush();

    expect(screen.queryByTestId("copilot-copy-chat")).toBeNull();
  });
});

describe("CopilotPanel edit and resend", () => {
  it("asks before it drops the messages after the edited one", async () => {
    const user = userEvent.setup();
    settledAnswer();
    renderPanel();
    await sendMessage(user, "hello");

    await user.click(screen.getByLabelText("Edit and resend"));
    const editor = screen.getByLabelText("Edit and resend") as HTMLTextAreaElement;
    await user.clear(editor);
    await user.type(editor, "hello, edited");
    await user.click(screen.getByTestId("copilot-edit-resend"));

    // Nothing is dropped yet: the confirmation is a separate step.
    expect(screen.getByText("Sending this removes every message after it and answers again.")).toBeTruthy();
    expect(service.startCopilotTurn).toHaveBeenCalledTimes(1);

    await user.click(screen.getByTestId("copilot-edit-confirm"));

    await waitFor(() => expect(service.startCopilotTurn).toHaveBeenCalledTimes(2));
    expect(store.turns[0].content).toBe("hello, edited");
    expect(store.turns).toHaveLength(2);
  });

  it("Cancel keeps the thread as it was", async () => {
    const user = userEvent.setup();
    settledAnswer();
    renderPanel();
    await sendMessage(user, "hello");

    await user.click(screen.getByLabelText("Edit and resend"));
    await user.click(screen.getByRole("button", { name: "Cancel" }));

    expect(screen.queryByTestId("copilot-edit-form")).toBeNull();
    expect(store.turns[0].content).toBe("hello");
    expect(service.startCopilotTurn).toHaveBeenCalledTimes(1);
  });
});

describe("CopilotPanel follow-up suggestions", () => {
  it("shows the suggestions under a finished answer and sends one on tap", async () => {
    const user = userEvent.setup();
    settledAnswer();
    renderPanel();
    await sendMessage(user, "What is open?");

    const followUps = screen.getByTestId("copilot-follow-ups");
    expect(followUps).toBeTruthy();
    const first = followUps.querySelector("button") as HTMLButtonElement;
    const label = first.textContent ?? "";
    expect(label.length).toBeGreaterThan(0);

    await user.click(first);

    await waitFor(() => expect(service.startCopilotTurn).toHaveBeenCalledTimes(2));
    const data = (service.startCopilotTurn.mock.calls.at(-1) as [string, unknown])[1] as {
      messages: { content: string }[];
    };
    expect(data.messages.at(-1)?.content).toBe(label);
  });
});
