/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { SWRConfig } from "swr";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { IModule, TProjectTemplate } from "@plane/types";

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

const toast = vi.hoisted(() => vi.fn());
vi.mock("@plane/blocks/toast", () => ({ setToast: toast }));

// The endpoint mocks: ModuleService (called through the store), TemplateService
// and ProjectPageService (called by the pickers).
const api = vi.hoisted(() => ({
  createModulePage: vi.fn(),
  linkModulePage: vi.fn(),
  unlinkModulePage: vi.fn(),
  listPageTemplates: vi.fn(),
  fetchAllPages: vi.fn(),
}));

vi.mock("@/services/module.service", () => ({
  ModuleService: class {
    createModulePage = api.createModulePage;
    linkModulePage = api.linkModulePage;
    unlinkModulePage = api.unlinkModulePage;
  },
}));
vi.mock("@/services/module_archive.service", () => ({
  ModuleArchiveService: class {
    getArchivedModules = vi.fn();
    getArchivedModuleDetails = vi.fn();
    archiveModule = vi.fn();
    restoreModule = vi.fn();
  },
}));
vi.mock("@/services/project", () => ({
  ProjectService: class {
    getProjectDetails = vi.fn();
  },
}));
vi.mock("@plane/services", async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>();
  return {
    ...actual,
    TemplateService: class {
      list = api.listPageTemplates;
    },
  };
});
vi.mock("@/services/page", () => ({
  ProjectPageService: class {
    fetchAll = api.fetchAllPages;
  },
}));

const pageState = vi.hoisted(() => ({
  page: undefined as { canCurrentUserAccessPage?: boolean } | undefined,
}));
const storeHooks = vi.hoisted(() => ({
  EPageStoreType: { PROJECT: "PROJECT_PAGE" },
  usePage: () => pageState.page,
}));
vi.mock("@/hooks/store", () => storeHooks);

const permissions = vi.hoisted(() => ({ canEdit: true }));
vi.mock("@/hooks/store/user", () => ({
  useUserPermissions: () => ({ allowPermissions: () => permissions.canEdit }),
}));

const moduleState = vi.hoisted(() => ({ store: undefined as unknown as import("@/store/module.store").ModulesStore }));
vi.mock("@/hooks/store/use-module", () => ({ useModule: () => moduleState.store }));

vi.mock("@/components/pages/detail/project-page-detail", () => ({
  ProjectPageDetail: (props: { pageId: string; embedded?: boolean }) => (
    <div data-testid="project-page-detail" data-page-id={props.pageId} data-embedded={String(props.embedded)} />
  ),
}));
vi.mock("@/components/common/logo-spinner", () => ({ LogoSpinner: () => <div data-testid="logo-spinner" /> }));

import { ModulesStore } from "@/store/module.store";
import { ModulePageTab } from "../module-page-tab";

const rootStore = { router: {}, favorite: { entityMap: {}, removeFavoriteFromStore: vi.fn() } } as any;

const MODULE = { id: "m1", name: "Q3 Launch", page_id: null } as unknown as IModule;

const templates: TProjectTemplate[] = [
  {
    id: "t1",
    name: "Module brief",
    icon: "",
    kind: "page",
    is_default: true,
    sort_order: 0,
    created_at: "",
    updated_at: "",
    sections: [{ id: "s1", heading: "Overview", order: 0 }],
  } as unknown as TProjectTemplate,
  {
    id: "t2",
    name: "Runbook",
    icon: "",
    kind: "page",
    is_default: false,
    sort_order: 1,
    created_at: "",
    updated_at: "",
    sections: [],
  } as unknown as TProjectTemplate,
];

const renderTab = () =>
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <ModulePageTab workspaceSlug="acme" projectId="p1" moduleId="m1" />
    </SWRConfig>
  );

describe("ModulePageTab", () => {
  beforeEach(() => {
    api.createModulePage.mockReset();
    api.linkModulePage.mockReset();
    api.unlinkModulePage.mockReset();
    api.listPageTemplates.mockReset();
    api.fetchAllPages.mockReset();
    toast.mockReset();
    permissions.canEdit = true;
    pageState.page = undefined;
    api.listPageTemplates.mockResolvedValue(templates);
    api.fetchAllPages.mockResolvedValue([
      { id: "page-a", name: "Roadmap", archived_at: null },
      { id: "page-b", name: "Research notes", archived_at: null },
    ]);
    moduleState.store = new ModulesStore(rootStore);
    moduleState.store.moduleMap = { m1: { ...MODULE } };
  });

  it("shows the empty state when the module has no page", () => {
    renderTab();
    expect(screen.getByText("This module has no page yet")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Create page" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Create from template" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Link existing page" })).toBeTruthy();
    expect(screen.queryByTestId("project-page-detail")).toBeNull();
  });

  it("creates a blank page and then shows it", async () => {
    const user = userEvent.setup();
    api.createModulePage.mockResolvedValue({ id: "page-new" });
    renderTab();

    await user.click(screen.getByRole("button", { name: "Create page" }));

    await waitFor(() => expect(api.createModulePage).toHaveBeenCalledWith("acme", "p1", "m1", {}));
    const detail = await screen.findByTestId("project-page-detail");
    expect(detail.getAttribute("data-page-id")).toBe("page-new");
    expect(detail.getAttribute("data-embedded")).toBe("true");
  });

  it("creates a page from a template, marking the default", async () => {
    const user = userEvent.setup();
    api.createModulePage.mockResolvedValue({ id: "page-from-template" });
    renderTab();

    await user.click(screen.getByRole("button", { name: "Create from template" }));

    expect(await screen.findByText("Module brief")).toBeTruthy();
    expect(api.listPageTemplates).toHaveBeenCalledWith("acme", "p1", "page");
    // the default template is marked; the other one is not
    expect(screen.getByText("Default")).toBeTruthy();
    expect(screen.getByText("Runbook")).toBeTruthy();
    expect(screen.getByText("No sections")).toBeTruthy();

    await user.click(screen.getByText("Module brief"));

    await waitFor(() => expect(api.createModulePage).toHaveBeenCalledWith("acme", "p1", "m1", { template_id: "t1" }));
    const detail = await screen.findByTestId("project-page-detail");
    expect(detail.getAttribute("data-page-id")).toBe("page-from-template");
  });

  it("links an existing page found by search", async () => {
    const user = userEvent.setup();
    api.linkModulePage.mockResolvedValue({ id: "page-b" });
    renderTab();

    await user.click(screen.getByRole("button", { name: "Link existing page" }));

    expect(await screen.findByText("Roadmap")).toBeTruthy();
    expect(api.fetchAllPages).toHaveBeenCalledWith("acme", "p1");
    expect(screen.getByText("Research notes")).toBeTruthy();

    await user.type(screen.getByPlaceholderText("Search project pages"), "research");
    expect(screen.queryByText("Roadmap")).toBeNull();
    expect(screen.getByText("Research notes")).toBeTruthy();

    await user.click(screen.getByText("Research notes"));

    await waitFor(() => expect(api.linkModulePage).toHaveBeenCalledWith("acme", "p1", "m1", "page-b"));
    const detail = await screen.findByTestId("project-page-detail");
    expect(detail.getAttribute("data-page-id")).toBe("page-b");
  });

  it("shows a clear message when the user cannot access the linked page", () => {
    moduleState.store.moduleMap = { m1: { ...MODULE, page_id: "page-secret" } };
    pageState.page = { canCurrentUserAccessPage: false };
    renderTab();

    expect(screen.getByText("You don't have access to this module's page")).toBeTruthy();
    expect(screen.queryByTestId("project-page-detail")).toBeNull();
  });

  it("renders the linked page when the user can access it", () => {
    moduleState.store.moduleMap = { m1: { ...MODULE, page_id: "page-1" } };
    pageState.page = { canCurrentUserAccessPage: true };
    renderTab();

    const detail = screen.getByTestId("project-page-detail");
    expect(detail.getAttribute("data-page-id")).toBe("page-1");
  });

  it("hides the empty-state actions when the user cannot edit the module", () => {
    permissions.canEdit = false;
    renderTab();

    expect(screen.getByText("This module has no page yet")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Create page" })).toBeNull();
  });
});
