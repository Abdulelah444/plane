/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@plane/i18n", async () => {
  // The copilot test translator, plus the priority names the chip shows, read
  // from the real work-item locale.
  const i18n = (await import("@/components/copilot/__tests__/test-i18n")).default;
  const en = (await import("../../../../../../../packages/i18n/src/locales/en/work-item.json")).default as {
    issue: { priority: Record<string, string> };
  };
  const priorities = en.issue.priority;
  return {
    ...i18n,
    useTranslation: () => ({
      ...i18n.useTranslation(),
      t: (key: string, params?: Record<string, unknown>) =>
        key.startsWith("issue.priority.")
          ? (priorities[key.split(".").pop() ?? ""] ?? key)
          : i18n.useTranslation().t(key, params),
    }),
  };
});

const store = vi.hoisted(() => ({
  surfaces: { inlineEntries: true, createForm: true },
}));
vi.mock("@/hooks/store/use-copilot", () => ({ useCopilot: () => store }));

// The stores that resolve a suggestion's display name.
vi.mock("@/hooks/store/use-label", () => ({
  useLabel: () => ({
    getProjectLabelIds: () => ["l1"],
    getLabelById: (id: string) => ({ l1: { id: "l1", name: "Tenancy" }, l2: { id: "l2", name: "Legal" } })[id] ?? null,
  }),
}));
vi.mock("@/hooks/store/use-module", () => ({
  useModule: () => ({ getModuleById: (id: string) => (id === "m1" ? { id: "m1", name: "Lease renewals" } : null) }),
}));
vi.mock("@/hooks/store/use-project-state", () => ({
  useProjectState: () => ({
    getStateById: (id: string) => (id === "s1" ? { id: "s1", name: "In review" } : undefined),
  }),
}));
vi.mock("@/hooks/store/use-member", () => ({
  useMember: () => ({ getUserDetails: (id: string) => (id === "u1" ? { id: "u1", display_name: "Ada" } : undefined) }),
}));

import { WorkItemSuggestions, type TWorkItemSuggestions } from "../work-item-suggestions";

const SUGGESTION: TWorkItemSuggestions = {
  label_ids: ["l1", "l2"],
  assignee_id: "u1",
  priority: "high",
  module_id: "m1",
  state_id: "s1",
};

const renderStrip = (overrides: Partial<Parameters<typeof WorkItemSuggestions>[0]> = {}) => {
  const onApply = vi.fn();
  const suggest = vi.fn(async () => SUGGESTION) as unknown as NonNullable<
    Parameters<typeof WorkItemSuggestions>[0]["suggest"]
  >;
  render(
    <WorkItemSuggestions
      projectId="p1"
      workspaceSlug="acme"
      title="Renew the lease"
      description="<p>Legal review</p>"
      values={{}}
      onApply={onApply}
      suggest={suggest}
      {...overrides}
    />
  );
  return { onApply, suggest };
};

describe("WorkItemSuggestions", () => {
  beforeEach(() => {
    store.surfaces.inlineEntries = true;
  });

  it("offers one chip per suggestion, each applying just its own field", async () => {
    const user = userEvent.setup();
    const { onApply } = renderStrip();

    await user.click(screen.getByTestId("work-item-suggestions-button"));

    expect((await screen.findByTestId("work-item-suggestion-label:l1")).textContent).toContain("Tenancy");
    expect(screen.getByTestId("work-item-suggestion-label:l2").textContent).toContain("Legal");
    expect(screen.getByTestId("work-item-suggestion-assignee").textContent).toContain("Ada");
    expect(screen.getByTestId("work-item-suggestion-priority").textContent).toContain("High");
    expect(screen.getByTestId("work-item-suggestion-module").textContent).toContain("Lease renewals");

    await user.click(screen.getByTestId("work-item-suggestion-apply-label:l2"));

    expect(onApply).toHaveBeenCalledWith({ label_ids: ["l2"] });
    // The applied chip leaves the row; the rest stay.
    await waitFor(() => expect(screen.queryByTestId("work-item-suggestion-label:l2")).toBeNull());
    expect(screen.getByTestId("work-item-suggestion-label:l1")).not.toBeNull();
  });

  it("applies an assignee and a priority with their own one-click chips", async () => {
    const user = userEvent.setup();
    const { onApply } = renderStrip();

    await user.click(screen.getByTestId("work-item-suggestions-button"));
    // Each click applies one suggestion and removes its chip; they are clicked
    // one at a time, waiting for the row to settle.
    await user.click(await screen.findByTestId("work-item-suggestion-apply-assignee"));
    await user.click(await screen.findByTestId("work-item-suggestion-apply-priority"));

    expect(onApply).toHaveBeenNthCalledWith(1, { assignee_ids: ["u1"] });
    expect(onApply).toHaveBeenNthCalledWith(2, { priority: "high" });
  });

  it("does not offer a field the form already has", async () => {
    const user = userEvent.setup();
    renderStrip({ values: { label_ids: ["l1"], priority: "high" } });

    await user.click(screen.getByTestId("work-item-suggestions-button"));

    await screen.findByTestId("work-item-suggestion-label:l2");
    expect(screen.queryByTestId("work-item-suggestion-label:l1")).toBeNull();
    expect(screen.queryByTestId("work-item-suggestion-priority")).toBeNull();
  });

  it("drops a suggestion the person closes", async () => {
    const user = userEvent.setup();
    renderStrip();

    await user.click(screen.getByTestId("work-item-suggestions-button"));
    await user.click(await screen.findByTestId("work-item-suggestion-dismiss-module"));

    expect(screen.queryByTestId("work-item-suggestion-module")).toBeNull();
  });

  it("a failed suggestion is simply no suggestions, never an error", async () => {
    const user = userEvent.setup();
    renderStrip({
      suggest: () => Promise.reject({ error: "down" }) as Promise<TWorkItemSuggestions>,
    });

    await user.click(screen.getByTestId("work-item-suggestions-button"));

    await waitFor(() =>
      expect(screen.getByTestId("work-item-suggestions-button").getAttribute("aria-busy")).toBe("false")
    );
    expect(screen.queryByTestId("work-item-suggestion-label:l1")).toBeNull();
  });

  it("is unavailable without a title", () => {
    renderStrip({ title: "" });
    expect((screen.getByTestId("work-item-suggestions-button") as HTMLButtonElement).disabled).toBe(true);
  });

  it("renders nothing when the inline entry points are switched off", () => {
    store.surfaces.inlineEntries = false;
    renderStrip();
    expect(screen.queryByTestId("work-item-suggestions")).toBeNull();
  });
});
