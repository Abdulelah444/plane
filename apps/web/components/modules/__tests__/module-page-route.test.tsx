/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("swr", () => ({
  default: (_key: string, fetcher: () => unknown) => {
    void fetcher();
    return { error: undefined };
  },
}));
vi.mock("@/hooks/store/use-module", () => ({
  useModule: () => ({
    fetchModuleDetails: vi.fn(),
    getModuleById: () => ({ id: "m1", name: "Module" }),
  }),
}));
vi.mock("@/hooks/store/use-project", () => ({
  useProject: () => ({ getProjectById: () => ({ id: "p1", name: "Project" }) }),
}));
vi.mock("@/hooks/use-app-router", () => ({ useAppRouter: () => ({ push: vi.fn() }) }));
vi.mock("@/hooks/use-local-storage", () => ({
  default: () => ({ setValue: vi.fn(), storedValue: "false" }),
}));
const copilotContext = vi.hoisted(() => ({ useCopilotContext: vi.fn() }));
vi.mock("@/hooks/store/use-copilot-context", () => copilotContext);
const moduleContext = vi.hoisted(() => ({
  input: { type: "module", id: "m1", title: "Module", summary: {} } as Record<string, unknown> | null,
}));
vi.mock("@/hooks/copilot/use-module-screen-context", () => ({ useModuleScreenContext: () => moduleContext.input }));

vi.mock("@/components/core/page-title", () => ({ PageHead: () => null }));
vi.mock("@/components/issues/issue-layouts/roots/module-layout-root", () => ({
  ModuleLayoutRoot: () => <div data-testid="module-layout-root" />,
}));
vi.mock("@/components/modules", () => ({
  ModuleAnalyticsSidebar: () => <div data-testid="analytics-sidebar" />,
}));
vi.mock("@/components/modules/module-page-tab", () => ({
  ModulePageTab: () => <div data-testid="module-page-tab" />,
}));

import ModuleIssuesPage from "@/app/(all)/[workspaceSlug]/(projects)/projects/(detail)/[projectId]/modules/(detail)/[moduleId]/page";

const params = { workspaceSlug: "acme", projectId: "p1", moduleId: "m1" };
const componentProps = { params } as any;

const renderAt = (url: string) =>
  render(
    <MemoryRouter initialEntries={[url]}>
      <ModuleIssuesPage {...componentProps} />
    </MemoryRouter>
  );

describe("module route tab", () => {
  beforeEach(() => {
    copilotContext.useCopilotContext.mockReset();
    moduleContext.input = { type: "module", id: "m1", title: "Module", summary: {} };
  });

  it("renders the work-item layout by default", () => {
    renderAt("/acme/projects/p1/modules/m1");
    expect(screen.getByTestId("module-layout-root")).toBeTruthy();
    expect(screen.getByTestId("analytics-sidebar")).toBeTruthy();
    expect(screen.queryByTestId("module-page-tab")).toBeNull();
  });

  it("renders the Page tab when ?tab=page is in the URL", () => {
    renderAt("/acme/projects/p1/modules/m1?tab=page");
    expect(screen.getByTestId("module-page-tab")).toBeTruthy();
    expect(screen.queryByTestId("module-layout-root")).toBeNull();
    expect(screen.queryByTestId("analytics-sidebar")).toBeNull();
    // the module layer registers on the Page tab too (the page layer registers
    // inside the embedded ProjectPageDetail, above the module in the chips)
    expect(copilotContext.useCopilotContext).toHaveBeenCalledWith(moduleContext.input);
  });
});
