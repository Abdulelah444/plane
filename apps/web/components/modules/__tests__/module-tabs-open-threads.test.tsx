/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { describe, expect, it, vi } from "vitest";

vi.mock("@plane/i18n", async () => {
  const module = await import("../../../../../packages/i18n/src/locales/en/module.json");
  const lookup = (key: string, params?: Record<string, unknown>): string => {
    let node: unknown = module.default;
    for (const part of key.split(".")) {
      node = node && typeof node === "object" ? (node as Record<string, unknown>)[part] : undefined;
    }
    if (typeof node !== "string") return key;
    return node.replace(/\{(\w+)\}/g, (_match, name: string) => String(params?.[name] ?? `{${name}}`));
  };
  return { useTranslation: () => ({ t: (key: string, params?: Record<string, unknown>) => lookup(key, params) }) };
});

const openCount = vi.hoisted(() => ({ value: 2 }));

vi.mock("@/components/pages/editor/comment-threads/open-thread-count", () => ({
  usePageOpenThreadCount: () => openCount.value,
}));

import { ModuleTabs } from "../module-tabs";

describe("ModuleTabs open-thread count", () => {
  it("shows the open-thread count as a separate badge, not part of the Page label", () => {
    openCount.value = 2;
    render(
      <MemoryRouter initialEntries={["/acme/projects/p1/modules/m1"]}>
        <Routes>
          <Route
            path="/:workspaceSlug/projects/:projectId/modules/:moduleId"
            element={<ModuleTabs workspaceSlug="acme" projectId="p1" moduleId="m1" pageId="page-1" />}
          />
        </Routes>
      </MemoryRouter>
    );

    // The label is plain "Page"; the count lives in its own badge, which is
    // announced to screen readers with a translated label.
    expect(screen.getByRole("tab", { name: /Page/ })).toBeTruthy();
    const badge = screen.getByTestId("module-page-open-thread-badge");
    expect(badge.textContent).toBe("2");
    expect(badge.getAttribute("aria-label")).toBe("2 open threads");
  });

  it("shows no badge when there are no open threads", () => {
    openCount.value = 0;
    render(
      <MemoryRouter initialEntries={["/acme/projects/p1/modules/m1"]}>
        <Routes>
          <Route
            path="/:workspaceSlug/projects/:projectId/modules/:moduleId"
            element={<ModuleTabs workspaceSlug="acme" projectId="p1" moduleId="m1" pageId="page-1" />}
          />
        </Routes>
      </MemoryRouter>
    );

    expect(screen.queryByTestId("module-page-open-thread-badge")).toBeNull();
  });
});
