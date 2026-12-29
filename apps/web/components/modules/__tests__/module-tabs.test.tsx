/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { describe, expect, it, vi } from "vitest";
import { getModuleTab } from "@/hooks/use-module-tab";
import { ModuleTabs } from "../module-tabs";

vi.mock("@plane/i18n", async () => {
  const module = await import("../../../../../packages/i18n/src/locales/en/module.json");
  const lookup = (key: string): string => {
    let node: unknown = module.default;
    for (const part of key.split(".")) {
      node = node && typeof node === "object" ? (node as Record<string, unknown>)[part] : undefined;
    }
    return typeof node === "string" ? node : key;
  };
  return { useTranslation: () => ({ t: (key: string) => lookup(key) }) };
});

const renderAt = (url: string) =>
  render(
    <MemoryRouter initialEntries={[url]}>
      <Routes>
        <Route
          path="/:workspaceSlug/projects/:projectId/modules/:moduleId"
          element={<ModuleTabs workspaceSlug="acme" projectId="p1" moduleId="m1" />}
        />
      </Routes>
    </MemoryRouter>
  );

describe("getModuleTab", () => {
  it("defaults to work_items", () => {
    expect(getModuleTab(null)).toBe("work_items");
    expect(getModuleTab("")).toBe("work_items");
    expect(getModuleTab("something_else")).toBe("work_items");
  });

  it("reads page from ?tab=page", () => {
    expect(getModuleTab("page")).toBe("page");
  });
});

describe("ModuleTabs", () => {
  it("shows Work items as the default tab", () => {
    renderAt("/acme/projects/p1/modules/m1");
    expect(screen.getByRole("tab", { name: "Work items" }).getAttribute("aria-selected")).toBe("true");
    expect(screen.getByRole("tab", { name: "Page" }).getAttribute("aria-selected")).toBe("false");
  });

  it("picks the Page tab from ?tab=page", () => {
    renderAt("/acme/projects/p1/modules/m1?tab=page");
    expect(screen.getByRole("tab", { name: "Page" }).getAttribute("aria-selected")).toBe("true");
    expect(screen.getByRole("tab", { name: "Work items" }).getAttribute("aria-selected")).toBe("false");
  });

  it("keeps the tab in the URL links", () => {
    renderAt("/acme/projects/p1/modules/m1");
    expect(screen.getByRole("tab", { name: "Page" }).getAttribute("href")).toContain("?tab=page");
    expect(screen.getByRole("tab", { name: "Work items" }).getAttribute("href")).not.toContain("tab=");
  });
});
