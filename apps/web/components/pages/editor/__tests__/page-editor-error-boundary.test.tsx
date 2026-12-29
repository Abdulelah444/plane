/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import * as React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("@plane/i18n", async () => {
  const page = await import("../../../../../../packages/i18n/src/locales/en/page.json");
  const lookup = (key: string): string => {
    let node: unknown = page.default;
    for (const part of key.split(".")) {
      node = node && typeof node === "object" ? (node as Record<string, unknown>)[part] : undefined;
    }
    return typeof node === "string" ? node : key;
  };
  return { useTranslation: () => ({ t: (key: string) => lookup(key) }) };
});

vi.mock("@/components/editor/document/editor", () => ({
  DocumentEditor: () => <div data-testid="read-only-editor" />,
}));
vi.mock("@/hooks/use-page-filters", () => ({
  usePageFilters: () => ({ fontSize: "large", fontStyle: "sans", isFullWidth: false }),
}));
vi.mock("@/hooks/store/use-workspace", () => ({
  useWorkspace: () => ({ getWorkspaceBySlug: () => ({ id: "ws-1" }) }),
}));

import { PageEditorErrorBoundary } from "../page-editor-error-boundary";

function ThrowingChild(): React.ReactElement {
  throw new Error("The editor view is not available.");
}

// eslint-disable-next-line no-console
const originalError = console.error;

describe("PageEditorErrorBoundary", () => {
  it("reports the failure with the reason and an Open read-only action instead of blanking", () => {
    console.error = vi.fn();
    try {
      const page = { id: "p-1", description_html: "<p>Stored body</p>" } as never;
      render(
        <PageEditorErrorBoundary page={page} projectId="proj-1" workspaceSlug="acme">
          <ThrowingChild />
        </PageEditorErrorBoundary>
      );

      expect(screen.getByText("This page could not be displayed")).toBeTruthy();
      expect(screen.getByText("The editor view is not available.")).toBeTruthy();
      expect(screen.getByRole("button", { name: "Open read-only" })).toBeTruthy();

      fireEvent.click(screen.getByRole("button", { name: "Open read-only" }));
      expect(screen.getByTestId("read-only-editor")).toBeTruthy();
    } finally {
      console.error = originalError;
    }
  });
});
