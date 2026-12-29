/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@plane/i18n", async () => {
  return {
    useTranslation: () => ({ t: (key: string) => key }),
  };
});

const router = vi.hoisted(() => ({ push: vi.fn(), back: vi.fn() }));
vi.mock("@/hooks/use-app-router", () => ({ useAppRouter: () => router }));

// SWR: call the fetcher once but expose a controllable error.
const swr = vi.hoisted(() => ({ error: undefined as Error | undefined }));
vi.mock("swr", () => ({
  default: (key: string, fetcher: () => unknown) => {
    if (key.startsWith("PAGE_DETAILS_")) {
      try {
        void fetcher();
      } catch {
        // expected in tests where fetch rejects
      }
    }
    return { error: swr.error };
  },
}));

const pageState = vi.hoisted(() => ({
  page: undefined as
    | (Record<string, unknown> & {
        id?: string;
        name?: string;
        canCurrentUserAccessPage?: boolean;
        deleted_at?: string | null;
      })
    | undefined,
}));

const pageHooks = vi.hoisted(() => ({
  EPageStoreType: { PROJECT: "PROJECT" },
  usePageStore: () => ({
    createPage: vi.fn(),
    fetchPageDetails: vi.fn(async () => pageState.page),
  }),
  usePage: () => pageState.page,
}));
vi.mock("@/hooks/store", () => pageHooks);
vi.mock("@/hooks/store/use-page", () => pageHooks);
vi.mock("@/hooks/store/use-page-store", () => pageHooks);

vi.mock("@/hooks/store/use-workspace", () => ({
  useWorkspace: () => ({ getWorkspaceBySlug: () => ({ id: "w1" }) }),
}));
vi.mock("@/hooks/store/use-editor-asset", () => ({
  useEditorAsset: () => ({ uploadEditorAsset: vi.fn(), duplicateEditorAsset: vi.fn() }),
}));
vi.mock("@/hooks/editor", () => ({
  useEditorConfig: () => ({ getEditorFileHandlers: () => ({}) }),
}));
vi.mock("@/hooks/store/use-copilot-context", () => ({ useCopilotContext: vi.fn() }));
vi.mock("@/hooks/copilot/use-page-screen-context", () => ({ usePageScreenContext: () => null }));
vi.mock("@/services/workspace.service", () => ({ WorkspaceService: vi.fn() }));
vi.mock("@/services/page", () => ({
  ProjectPageService: vi.fn(),
  ProjectPageVersionService: vi.fn(),
}));

// Stub heavy children so the test focuses on the states and embedding.
vi.mock("@/components/common/logo-spinner", () => ({ LogoSpinner: () => <div data-testid="logo-spinner" /> }));
vi.mock("@/components/core/page-title", () => ({ PageHead: () => null }));
vi.mock("@/components/issues/peek-overview", () => ({ IssuePeekOverview: () => null }));
vi.mock("@/components/pages/editor/comment-threads/provider", () => ({
  PageCommentThreadsProvider: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));
vi.mock("@/components/pages/editor/comment-threads/page-with-comments", () => ({
  PageWithComments: () => <div data-testid="page-with-comments" />,
}));
vi.mock("@/components/pages/header/actions", () => ({
  PageHeaderActions: () => <div data-testid="page-header-actions" />,
}));
vi.mock("@/components/pages/header/syncing-badge", () => ({ PageSyncingBadge: () => null }));
vi.mock("@/store/page-comments", () => ({
  PageCommentProvider: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  PageCommentStore: vi.fn(),
}));

import { ProjectPageDetail } from "../project-page-detail";

const renderDetail = (ui: React.ReactElement) => render(<MemoryRouter>{ui}</MemoryRouter>);

const baseProps = { workspaceSlug: "acme", projectId: "p1", pageId: "page-1" };

describe("ProjectPageDetail", () => {
  beforeEach(() => {
    router.push.mockReset();
    swr.error = undefined;
    pageState.page = undefined;
  });

  it("renders the loading state while the page is not loaded", () => {
    renderDetail(<ProjectPageDetail {...baseProps} />);
    expect(screen.getByTestId("logo-spinner")).toBeTruthy();
  });

  it("renders the not-found state when fetching fails", () => {
    swr.error = new Error("not found");
    renderDetail(<ProjectPageDetail {...baseProps} />);
    expect(screen.getByText("page_not_found.title")).toBeTruthy();
    expect(screen.getByText("page_not_found.description")).toBeTruthy();
  });

  it("renders the no-access state when the user cannot access the page", () => {
    pageState.page = { id: "page-1", name: "Spec", canCurrentUserAccessPage: false };
    renderDetail(<ProjectPageDetail {...baseProps} />);
    expect(screen.getByText("page_not_found.title")).toBeTruthy();
  });

  it("does not render embedded actions in route mode", () => {
    pageState.page = { id: "page-1", name: "Spec", canCurrentUserAccessPage: true };
    renderDetail(<ProjectPageDetail {...baseProps} />);
    expect(screen.getByTestId("page-with-comments")).toBeTruthy();
    expect(screen.queryByTestId("page-header-actions")).toBeNull();
  });

  it("renders the compact page actions toolbar in embedded mode", () => {
    pageState.page = { id: "page-1", name: "Spec", canCurrentUserAccessPage: true };
    renderDetail(<ProjectPageDetail {...baseProps} embedded />);
    expect(screen.getByTestId("page-header-actions")).toBeTruthy();
  });

  it("calls onDeleted instead of redirecting in embedded mode", () => {
    pageState.page = { id: "page-1", name: "Spec", canCurrentUserAccessPage: true, deleted_at: "2024-01-01" };
    const onDeleted = vi.fn();
    renderDetail(<ProjectPageDetail {...baseProps} embedded onDeleted={onDeleted} />);
    expect(onDeleted).toHaveBeenCalled();
    expect(router.push).not.toHaveBeenCalled();
  });

  it("redirects to the pages list when the page is deleted in route mode", () => {
    pageState.page = { id: "page-1", name: "Spec", canCurrentUserAccessPage: true, deleted_at: "2024-01-01" };
    renderDetail(<ProjectPageDetail {...baseProps} />);
    expect(router.push).toHaveBeenCalledWith("/acme/projects/p1/pages");
  });
});
