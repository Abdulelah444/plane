/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import * as React from "react";
import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { describe, expect, it, vi } from "vitest";

vi.mock("@plane/i18n", async () => {
  const module = await import("../../../../../packages/i18n/src/locales/en/module.json");
  const common = await import("../../../../../packages/i18n/src/locales/en/common.json");
  const bundles = [module.default, common.default];

  const lookup = (key: string): string => {
    for (const bundle of bundles) {
      let node: unknown = bundle;
      for (const part of key.split(".")) {
        node = node && typeof node === "object" ? (node as Record<string, unknown>)[part] : undefined;
      }
      if (typeof node === "string") return node;
    }
    return key;
  };

  return { useTranslation: () => ({ t: (key: string) => lookup(key) }) };
});

const moduleState = vi.hoisted(() => ({
  module: { id: "m1", name: "Q3 Launch", page_id: "page-1" as string | null },
}));

const permissions = vi.hoisted(() => ({ isAdmin: true }));

vi.mock("@/hooks/store/use-issues", () => ({
  useIssues: () => ({
    issuesFilter: { issueFilters: { displayFilters: { layout: "list" } } },
    issues: { getGroupIssueCount: () => 0 },
  }),
}));
vi.mock("@/hooks/use-issues-actions", () => ({
  useIssuesActions: () => ({ updateFilters: vi.fn() }),
}));
vi.mock("@/hooks/store/use-module", () => ({
  useModule: () => ({
    getModuleById: () => moduleState.module,
    unlinkModulePage: vi.fn(),
  }),
}));
vi.mock("@/hooks/store/use-project", () => ({
  useProject: () => ({ currentProjectDetails: { id: "p1" }, loader: undefined }),
}));
vi.mock("@/hooks/store/user", () => ({
  useUserPermissions: () => ({ allowPermissions: () => permissions.isAdmin }),
}));
vi.mock("@/hooks/use-app-router", () => ({ useAppRouter: () => ({ push: vi.fn() }) }));
vi.mock("@/hooks/use-local-storage", () => ({
  default: () => ({ setValue: vi.fn(), storedValue: "false" }),
}));
vi.mock("@/hooks/use-platform-os", () => ({ usePlatformOS: () => ({ isMobile: false }) }));
vi.mock("@/hooks/store/use-command-palette", () => ({
  useCommandPalette: () => ({ toggleCreateIssueModal: vi.fn() }),
}));

vi.mock("@/components/breadcrumbs/common", () => ({ CommonProjectBreadcrumbs: () => null }));
vi.mock("@/components/breadcrumbs/use-project-crumb-props", () => ({ useProjectCrumbProps: () => ({}) }));
vi.mock("@/components/common/breadcrumb-link", () => ({ BreadcrumbLink: () => null }));
vi.mock("@/components/dropdowns/module/module-select", () => ({ ModuleSelect: () => null }));
vi.mock("@/components/analytics/work-items/modal", () => ({ WorkItemsModal: () => null }));
vi.mock("@/components/copilot/ask-copilot-button", () => ({ AskCopilotButton: () => null }));
vi.mock("@/components/pinned/pin-button", () => ({ PinButton: () => null }));
vi.mock("@/components/modules", () => ({ ModuleQuickActions: () => null }));
vi.mock("@/components/modules/module-page-unlink-button", () => ({
  ModulePageUnlinkButton: () => <div data-testid="unlink-page" />,
}));
vi.mock("@/components/issues/issue-layouts/filters", () => ({
  LayoutSelection: () => <div data-testid="layout-selection" />,
  MobileLayoutSelection: () => <div data-testid="mobile-layout-selection" />,
  FiltersDropdown: ({ children }: { children?: React.ReactNode }) => (
    <div data-testid="filters-dropdown">{children}</div>
  ),
  DisplayFiltersSelection: () => <div data-testid="display-filters-selection" />,
}));
vi.mock("@/components/work-item-filters/filters-toggle", () => ({
  WorkItemFiltersToggle: () => <div data-testid="work-item-filters-toggle" />,
}));

vi.mock("@plane/blocks/breadcrumb", () => {
  const Breadcrumbs = ({ children }: { children?: React.ReactNode }) => React.createElement("nav", null, children);
  Breadcrumbs.Item = ({ component }: { component?: React.ReactNode }) =>
    React.createElement(React.Fragment, null, component);
  return { Breadcrumbs };
});
vi.mock("@plane/blocks/layout", () => {
  const Header = ({ children }: { children?: React.ReactNode }) => React.createElement("div", null, children);
  Header.LeftItem = ({ children }: { children?: React.ReactNode }) => React.createElement("div", null, children);
  Header.RightItem = ({ children }: { children?: React.ReactNode }) => React.createElement("div", null, children);
  return { Header };
});

import { ModuleIssuesHeader } from "@/app/(all)/[workspaceSlug]/(projects)/projects/(detail)/[projectId]/modules/(detail)/header";

const renderHeaderAt = (url: string) =>
  render(
    <MemoryRouter initialEntries={[url]}>
      <Routes>
        <Route path="/:workspaceSlug/projects/:projectId/modules/:moduleId" element={<ModuleIssuesHeader />} />
      </Routes>
    </MemoryRouter>
  );

describe("ModuleIssuesHeader tabs", () => {
  it("shows the work-item controls on the Work items tab", () => {
    renderHeaderAt("/acme/projects/p1/modules/m1");

    expect(screen.getByTestId("layout-selection")).toBeTruthy();
    expect(screen.getByTestId("mobile-layout-selection")).toBeTruthy();
    expect(screen.getByTestId("work-item-filters-toggle")).toBeTruthy();
    expect(screen.getByTestId("filters-dropdown")).toBeTruthy();
    expect(screen.getByTestId("display-filters-selection")).toBeTruthy();
    expect(screen.getAllByRole("button", { name: "Analytics" }).length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: "Add work item" })).toBeTruthy();
    expect(screen.queryByTestId("unlink-page")).toBeNull();
  });

  it("hides the work-item controls on the Page tab", () => {
    renderHeaderAt("/acme/projects/p1/modules/m1?tab=page");

    expect(screen.queryByTestId("layout-selection")).toBeNull();
    expect(screen.queryByTestId("mobile-layout-selection")).toBeNull();
    expect(screen.queryByTestId("work-item-filters-toggle")).toBeNull();
    expect(screen.queryByTestId("filters-dropdown")).toBeNull();
    expect(screen.queryByTestId("display-filters-selection")).toBeNull();
    expect(screen.queryAllByRole("button", { name: "Analytics" })).toEqual([]);
    expect(screen.queryByRole("button", { name: "Add work item" })).toBeNull();
    // the Page tab keeps the module tabs and shows its own page action
    expect(screen.getByRole("tab", { name: /Page/ }).getAttribute("aria-selected")).toBe("true");
    expect(screen.getByTestId("unlink-page")).toBeTruthy();
    // the linked page's count badges the Page tab
    expect(screen.getByTestId("module-page-count-badge")).toBeTruthy();
  });
});
