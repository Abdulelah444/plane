/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  createModulePage: vi.fn(),
  linkModulePage: vi.fn(),
  unlinkModulePage: vi.fn(),
}));

vi.mock("@/services/module.service", () => ({
  ModuleService: class {
    createModulePage = mocks.createModulePage;
    linkModulePage = mocks.linkModulePage;
    unlinkModulePage = mocks.unlinkModulePage;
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

import { ModulesStore } from "./module.store";

const rootStore = { router: {}, favorite: { entityMap: {}, removeFavoriteFromStore: vi.fn() } } as any;

describe("ModulesStore module page actions", () => {
  let store: ModulesStore;

  beforeEach(() => {
    mocks.createModulePage.mockReset();
    mocks.linkModulePage.mockReset();
    mocks.unlinkModulePage.mockReset();
    store = new ModulesStore(rootStore);
    store.moduleMap = { m1: { id: "m1", name: "Module", page_id: null } as any };
  });

  it("createModulePage stores the linked page id on the module", async () => {
    mocks.createModulePage.mockResolvedValue({ id: "p1" });
    const page = await store.createModulePage("ws", "pr", "m1", { template_id: "t1" });
    expect(page).toEqual({ id: "p1" });
    expect(mocks.createModulePage).toHaveBeenCalledWith("ws", "pr", "m1", { template_id: "t1" });
    expect(store.moduleMap.m1.page_id).toBe("p1");
  });

  it("linkModulePage links an existing page and stores its id", async () => {
    mocks.linkModulePage.mockResolvedValue({ id: "p2" });
    const page = await store.linkModulePage("ws", "pr", "m1", "p2");
    expect(page).toEqual({ id: "p2" });
    expect(mocks.linkModulePage).toHaveBeenCalledWith("ws", "pr", "m1", "p2");
    expect(store.moduleMap.m1.page_id).toBe("p2");
  });

  it("unlinkModulePage clears the module page id", async () => {
    store.moduleMap.m1.page_id = "p1";
    mocks.unlinkModulePage.mockResolvedValue(undefined);
    await store.unlinkModulePage("ws", "pr", "m1");
    expect(mocks.unlinkModulePage).toHaveBeenCalledWith("ws", "pr", "m1");
    expect(store.moduleMap.m1.page_id).toBeNull();
  });
});
