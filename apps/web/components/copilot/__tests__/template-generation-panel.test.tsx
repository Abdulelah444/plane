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
    },
  };
});

// The panel follows its run outside itself; the tracker talks to the service too.
vi.mock("@/store/generation-tracker.store", () => ({ generationTracker: { start: vi.fn(), update: vi.fn() } }));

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

describe("template generation panel outcomes", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("shows a partly filled section with a warning and what is missing", async () => {
    await openFinishedRun();
    expect(screen.getByText("Partly filled")).toBeTruthy();
    expect(screen.getByText(/^Partly filled — still missing:/)).toBeTruthy();
    expect(screen.getByText(/Who may call: a value is required/)).toBeTruthy();
  });

  it("shows a failed section with its real reason", async () => {
    await openFinishedRun();
    expect(screen.getByText("Visual document")).toBeTruthy();
    expect(screen.getByText("The AI provider timed out")).toBeTruthy();
  });

  it("counts a partly filled section as done on the document", async () => {
    await openFinishedRun();
    // A partial section has content, so it is offered for accept and regenerate.
    const acceptButtons = screen.getAllByRole("button", { name: "Accept" });
    expect(acceptButtons.length).toBe(2);
  });
});
