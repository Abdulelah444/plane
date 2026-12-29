/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect } from "react";
import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { storeState } = vi.hoisted(() => {
  const state = {
    comments: [] as unknown[],
    fetchComments: vi.fn(async () => state.comments),
    clear: vi.fn(),
    getComments: () => state.comments as never[],
    setThreadResolved: vi.fn(async () => []),
    createComment: vi.fn(async () => ({})),
    removeComment: vi.fn(async () => undefined),
  };
  return { storeState: state };
});

vi.mock("@/store/page-comments", () => ({
  usePageCommentStore: () => storeState,
}));
vi.mock("@plane/i18n", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock("@plane/blocks/toast", () => ({ setToast: vi.fn() }));
vi.mock("@plane/editor", () => ({
  requestPageCommentMark: vi.fn(() => true),
  waitForPageCommentMark: vi.fn(async () => true),
}));
vi.mock("@/components/issues/issue-detail/comment-threads/provider", () => ({}));
vi.mock("../open-thread-count", () => ({ pageOpenThreadCountKey: () => "key" }));
vi.mock("../gutter-card", () => ({ PageCommentGutterCard: () => null }));
vi.mock("swr", () => ({ mutate: vi.fn() }));

import { PageCommentThreadsProvider, usePageCommentThreads } from "../provider";

function Probe() {
  const { activeThreadId, isPanelOpen, setEditorRef } = usePageCommentThreads();
  useEffect(() => {
    const reveal = vi.fn(() => true);
    setEditorRef({
      current: {
        revealCommentThread: reveal,
        setResolvedCommentThreads: vi.fn(),
        setCommentThreadAriaLabels: vi.fn(),
        setActiveCommentThread: vi.fn(),
        emitRealTimeUpdate: vi.fn(),
        hasCommentThread: vi.fn(() => true),
        removeCommentThread: vi.fn(),
      } as never,
    });
    (window as unknown as { __reveal?: ReturnType<typeof vi.fn> }).__reveal = reveal;
  }, [setEditorRef]);
  return (
    <div>
      <span data-testid="active">{activeThreadId ?? "none"}</span>
      <span data-testid="open">{String(isPanelOpen)}</span>
    </div>
  );
}

const renderAt = (url: string) =>
  render(
    <MemoryRouter initialEntries={[url]}>
      <PageCommentThreadsProvider workspaceSlug="acme" projectId="p1" pageId="page-1">
        <Probe />
      </PageCommentThreadsProvider>
    </MemoryRouter>
  );

describe("PageCommentThreadsProvider ?thread= deep link", () => {
  beforeEach(() => {
    storeState.comments = [];
    storeState.fetchComments.mockClear();
  });

  it("opens the panel on the thread and reveals its highlight", async () => {
    renderAt("/acme/projects/p1/pages/page-1?thread=thread-1");
    expect(screen.getByTestId("active").textContent).toBe("thread-1");
    expect(screen.getByTestId("open").textContent).toBe("true");
    await waitFor(() =>
      expect((window as unknown as { __reveal?: ReturnType<typeof vi.fn> }).__reveal).toHaveBeenCalledWith("thread-1")
    );
  });

  it("opens the panel on a spot thread deep link and reveals its spot", async () => {
    renderAt("/acme/projects/p1/pages/page-1?thread=spot-9");
    expect(screen.getByTestId("active").textContent).toBe("spot-9");
    expect(screen.getByTestId("open").textContent).toBe("true");
    await waitFor(() =>
      expect((window as unknown as { __reveal?: ReturnType<typeof vi.fn> }).__reveal).toHaveBeenCalledWith("spot-9")
    );
  });

  it("keeps the panel closed without a thread param", () => {
    renderAt("/acme/projects/p1/pages/page-1");
    expect(screen.getByTestId("active").textContent).toBe("none");
    expect(screen.getByTestId("open").textContent).toBe("false");
  });
});
