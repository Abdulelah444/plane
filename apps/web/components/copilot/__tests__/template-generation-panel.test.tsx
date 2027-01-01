/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@plane/i18n", async () => await import("./test-i18n").then((module) => module.default));

const service = vi.hoisted(() => ({
  fetchRun: vi.fn(),
  start: vi.fn(),
  stop: vi.fn(),
  regenerateSection: vi.fn(),
  regenerateDependants: vi.fn(),
  list: vi.fn(),
  resolve: vi.fn(),
}));

vi.mock("@plane/services", async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>();
  return {
    ...actual,
    TemplateGenerationService: class {
      fetchRun = service.fetchRun;
      start = service.start;
      stop = service.stop;
      regenerateSection = service.regenerateSection;
      regenerateDependants = service.regenerateDependants;
      list = service.list;
      resolve = service.resolve;
    },
  };
});

// The panel follows its run outside itself; the tracker talks to the service too.
vi.mock("@/store/generation-tracker.store", () => ({
  generationTracker: { start: vi.fn(), update: vi.fn(), stop: vi.fn() },
}));

// The window reads the workspace id for the read-only editor; without a workspace
// the draft is not rendered, which is what these tests exercise.
vi.mock("@/hooks/store/use-workspace", () => ({ useWorkspace: () => ({ getWorkspaceBySlug: () => undefined }) }));

// The read-only editor is heavy (ProseMirror); the panel only mounts it when a
// section has content and a workspace id, so a stub is enough here.
vi.mock("@/components/editor/rich-text", () => ({ RichTextEditor: () => null }));

// The phone breakpoint is read through matchMedia; jsdom has none.
if (typeof window !== "undefined" && !window.matchMedia) {
  window.matchMedia = ((query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
    addListener: () => undefined,
    removeListener: () => undefined,
    dispatchEvent: () => false,
  })) as unknown as typeof window.matchMedia;
}

import { TemplateGenerationPanel } from "@/components/copilot/template-generation-panel";

const section = (over: Record<string, unknown>) => ({
  key: "requests",
  heading: "Requests",
  order: 0,
  status: "done",
  html: "",
  markdown: "",
  error: "",
  attempts: 1,
  elapsed_ms: 12,
  ...over,
});

const RUN = {
  id: "run-1",
  status: "done",
  provider: "Stub",
  model: "m",
  source_name: "source.md",
  source_chars: 10,
  source_truncated: false,
  source_limit: 1000,
  error: "",
  sections: [
    section({ key: "needs", heading: "Needs" }),
    section({
      key: "requests",
      heading: "Requests",
      status: "partial",
      error: "Who may call: a value is required",
    }),
    section({ key: "visual", heading: "Visual document", status: "failed", error: "The AI provider timed out" }),
  ],
};

/** Start a run and let the panel's polling fallback read it: it then shows the sections. */
const openFinishedRun = async () => {
  service.start.mockResolvedValue(RUN);
  service.fetchRun.mockResolvedValue(RUN);
  render(
    <TemplateGenerationPanel
      workspaceSlug="w"
      projectId="p"
      templateId="t"
      targetKind="issue"
      targetId="i"
      onAccept={vi.fn()}
      onClose={vi.fn()}
    />
  );
  const { default: userEvent } = await import("@testing-library/user-event");
  await userEvent.type(screen.getByPlaceholderText(/paste the source/i), "A source document.");
  await userEvent.click(screen.getByRole("button", { name: "Generate" }));
  await screen.findByText("Requests");
};

describe("template generation window outcomes", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    service.list.mockResolvedValue([]);
    service.resolve.mockResolvedValue(RUN);
  });

  it("lists every section with its status word", async () => {
    await openFinishedRun();
    // The list shows each heading and its status word.
    expect(screen.getAllByText("Needs").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Requests").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Visual document").length).toBeGreaterThan(0);
    expect(screen.getByText("Partly filled")).toBeTruthy();
    expect(screen.getByText("Failed")).toBeTruthy();
  });

  it("shows the selected section's failure reason in the detail pane", async () => {
    await openFinishedRun();
    // Select the failed section to see its reason in the right pane.
    const { default: userEvent } = await import("@testing-library/user-event");
    await userEvent.click(screen.getAllByText("Visual document")[0]);
    expect(screen.getByText("The AI provider timed out")).toBeTruthy();
    expect(screen.getByText(/The model did not return a usable answer/)).toBeTruthy();
  });

  it("offers Discard and Keep mine for the selected section with content", async () => {
    await openFinishedRun();
    const { default: userEvent } = await import("@testing-library/user-event");
    // The first section ("Needs") is auto-selected; it has content.
    await userEvent.click(screen.getAllByText("Needs")[0]);
    expect(screen.getByRole("button", { name: /^Discard/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Keep mine" })).toBeTruthy();
  });

  it("labels Accept with the count of sections that will be written", async () => {
    await openFinishedRun();
    // Two sections have content (Needs done, Requests partial); the failed one does not.
    expect(screen.getByRole("button", { name: /^Accept 2 sections/ })).toBeTruthy();
  });

  it("discards the selected section with Alt+D", async () => {
    await openFinishedRun();
    const { default: userEvent } = await import("@testing-library/user-event");
    await userEvent.click(screen.getAllByText("Needs")[0]);
    const list = screen.getByRole("list", { name: "Sections" });
    await userEvent.keyboard("{Alt>}d{/Alt}");
    // The selected section is now discarded: its row shows "Discarded".
    expect(screen.getByText("Discarded")).toBeTruthy();
    void list;
  });

  it("accepts once and passes the whole run with per-section decisions", async () => {
    const onAccept = vi.fn();
    service.start.mockResolvedValue(RUN);
    service.fetchRun.mockResolvedValue(RUN);
    render(
      <TemplateGenerationPanel
        workspaceSlug="w"
        projectId="p"
        templateId="t"
        targetKind="issue"
        targetId="i"
        onAccept={onAccept}
        onClose={vi.fn()}
      />
    );
    const { default: userEvent } = await import("@testing-library/user-event");
    await userEvent.type(screen.getByPlaceholderText(/paste the source/i), "A source document.");
    await userEvent.click(screen.getByRole("button", { name: "Generate" }));
    await screen.findByText("Requests");
    await userEvent.click(screen.getByRole("button", { name: /^Accept 2 sections/ }));
    await userEvent.click(screen.getByRole("button", { name: /^Accept 2 sections/ }));
    expect(onAccept).toHaveBeenCalledTimes(1);
    const result = onAccept.mock.calls[0][0];
    expect(result.run).toBe(RUN);
    expect(result.useGenerated).toEqual({});
    expect(result.discarded).toEqual({});
  });
});
