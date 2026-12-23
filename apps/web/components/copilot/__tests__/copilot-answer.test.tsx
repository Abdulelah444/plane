/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { render as rtlRender, screen, within } from "@testing-library/react";
import type { ReactElement } from "react";
import { MemoryRouter } from "react-router";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { TAICopilotToolResult } from "@plane/types";
import { CopilotAnswer, CopilotWorkItemCard } from "../copilot-answer-view";
import { CopilotChartCard } from "../copilot-chart-card";

vi.mock("@plane/i18n", async () => await import("./test-i18n").then((module) => module.default));

// A link needs a router; every render below gets an in-memory one.
const render = (ui: ReactElement) => rtlRender(<MemoryRouter>{ui}</MemoryRouter>);

/** Read one attribute without the jest-dom matchers this suite does not load. */
const attr = (element: HTMLElement, name: string) => element.getAttribute(name);

// The chart components are the app's own; the tests only care that the right
// chart kind was picked and fed the numbers, so each stands in for itself.
vi.mock("@plane/blocks/charts/bar-chart", () => ({
  BarChart: (props: { data: { name: string; value: number }[] }) => (
    <div data-testid="bar-chart">{props.data.map((point) => `${point.name}=${point.value}`).join(",")}</div>
  ),
}));
vi.mock("@plane/blocks/charts/line-chart", () => ({
  LineChart: (props: { data: { name: string; value: number; comparison?: number }[] }) => (
    <div data-testid="line-chart">{props.data.map((point) => `${point.name}=${point.value}`).join(",")}</div>
  ),
}));
vi.mock("@plane/blocks/charts/pie-chart", () => ({
  PieChart: (props: { data: { name: string; value: number }[] }) => (
    <div data-testid="pie-chart">{props.data.map((point) => `${point.name}=${point.value}`).join(",")}</div>
  ),
}));
vi.mock("@plane/blocks/charts/area-chart", () => ({
  AreaChart: (props: { data: { name: string; value: number; ideal?: number }[] }) => (
    <div data-testid="area-chart">{props.data.map((point) => `${point.name}=${point.value}`).join(",")}</div>
  ),
}));

// The app stores the card reads: a work item's live state comes from here.
const member = vi.hoisted(() => ({
  getUserDetails: vi.fn((id: string) => (id === "u1" ? { display_name: "Aarti Rao" } : undefined)),
}));
const states = vi.hoisted(() => ({
  getStateById: vi.fn((id?: string) =>
    id === "s-done"
      ? { id: "s-done", name: "Done", color: "#16a34a" }
      : { id: "s-todo", name: "Todo", color: "#3f76ff" }
  ),
  getProjectStates: vi.fn(() => [
    { id: "s-todo", name: "Todo", color: "#3f76ff" },
    { id: "s-done", name: "Done", color: "#16a34a" },
  ]),
}));
const projects = vi.hoisted(() => ({
  getProjectById: vi.fn((id?: string | null) => (id === "p1" ? { id: "p1" } : undefined)),
  getProjectByIdentifier: vi.fn(() => undefined),
}));
const issues = vi.hoisted(() => ({ issueMap: {} as Record<string, Record<string, unknown>> }));

vi.mock("@/hooks/store/use-member", () => ({ useMember: () => member }));
vi.mock("@/hooks/store/use-project-state", () => ({ useProjectState: () => states }));
vi.mock("@/hooks/store/use-project", () => ({ useProject: () => projects }));
vi.mock("@/hooks/store/use-issues", () => ({ useIssues: () => issues }));
vi.mock("@/hooks/store/use-router-params", () => ({ useRouterParams: () => ({ projectId: "p1" }) }));

const result = (overrides: Partial<TAICopilotToolResult>): TAICopilotToolResult => ({
  id: "r1",
  tool: "search_work_items",
  result: {},
  arguments: {},
  ...overrides,
});

beforeEach(() => {
  vi.clearAllMocks();
  issues.issueMap = {};
});

describe("CopilotWorkItemCard", () => {
  const item = {
    id: "i1",
    identifier: "OWNIT-12",
    name: "Rename the billing plan",
    stateId: "s-todo",
    stateName: "Todo",
    assigneeIds: ["u1"],
    assigneeNames: [],
    priority: "high",
    projectId: "p1",
  };

  it("renders a clickable card with state, assignee and priority", () => {
    render(<CopilotWorkItemCard workspaceSlug="acme" item={item} editable={false} onChangeState={vi.fn()} />);

    const card = screen.getByTestId("copilot-work-item-card");
    // The title deep-links to the work item in the project.
    expect(attr(within(card).getByTestId("copilot-work-item-link"), "href")).toBe("/acme/projects/p1/issues/i1");
    expect(card.textContent).toContain("OWNIT-12");
    expect(card.textContent).toContain("Rename the billing plan");
    // State, priority and the live member name all show.
    expect(card.textContent).toContain("Todo");
    expect(within(card).getByTestId("copilot-work-item-priority").textContent).toBe("High");
    expect(within(card).getByTestId("copilot-work-item-assignees").textContent).toBe("Aarti Rao");
  });

  it("shows the live state from the store, not the snapshot in the result", () => {
    issues.issueMap = { i1: { id: "i1", project_id: "p1", state_id: "s-done", priority: "low" } };
    render(<CopilotWorkItemCard workspaceSlug="acme" item={item} editable={false} onChangeState={vi.fn()} />);

    const card = screen.getByTestId("copilot-work-item-card");
    expect(card.textContent).toContain("Done");
    expect(within(card).getByTestId("copilot-work-item-priority").textContent).toBe("Low");
  });

  it("changes the state through the inline quick action", async () => {
    const onChangeState = vi.fn().mockResolvedValue(undefined);
    const user = userEvent.setup();
    render(<CopilotWorkItemCard workspaceSlug="acme" item={item} editable onChangeState={onChangeState} />);

    // The popover lists every project state; picking one applies it.
    await user.click(screen.getByTestId("copilot-work-item-state"));
    const options = await screen.findAllByTestId("copilot-work-item-state-option");
    const done = options.find((option) => option.textContent?.includes("Done"));
    expect(done).toBeDefined();
    await user.click(done!);

    expect(onChangeState).toHaveBeenCalledWith(item, "s-done");
  });
});

describe("CopilotChartCard", () => {
  it("draws a bar chart for grouped counts", () => {
    render(
      <CopilotChartCard
        chart={{
          kind: "bar",
          title: "Work items by priority",
          metricLabel: "Work items",
          points: [
            { key: "high", name: "High", value: 4 },
            { key: "low", name: "Low", value: 2 },
          ],
        }}
      />
    );
    expect(attr(screen.getByTestId("copilot-chart"), "data-chart-kind")).toBe("bar");
    expect(screen.getByTestId("bar-chart").textContent).toBe("High=4,Low=2");
  });

  it("draws a line chart with a comparison series", () => {
    render(
      <CopilotChartCard
        chart={{
          kind: "line",
          title: "Created vs completed",
          metricLabel: "Created",
          points: [{ key: "w1", name: "w1", value: 5 }],
          comparison: { label: "Completed", points: [{ key: "w1", name: "w1", value: 3 }] },
        }}
      />
    );
    expect(screen.getByTestId("line-chart").textContent).toBe("w1=5");
  });

  it("draws a pie chart for a few categories", () => {
    render(
      <CopilotChartCard
        chart={{
          kind: "pie",
          title: "Work items by state",
          metricLabel: "Work items",
          points: [
            { key: "todo", name: "Todo", value: 3 },
            { key: "done", name: "Done", value: 7 },
          ],
        }}
      />
    );
    expect(screen.getByTestId("pie-chart").textContent).toBe("Todo=3,Done=7");
  });

  it("draws a burndown as remaining work with a summary", () => {
    render(
      <CopilotChartCard
        chart={{
          kind: "burndown",
          title: "Burndown · Sprint 4",
          metricLabel: "Remaining",
          points: [
            { key: "d1", name: "d1", value: 10, ideal: 10 },
            { key: "d2", name: "d2", value: 6, ideal: 5 },
          ],
          summary: { total: 10, completed: 4, remaining: 6 },
        }}
      />
    );
    expect(screen.getByTestId("area-chart").textContent).toBe("d1=10,d2=6");
    expect(screen.getByTestId("copilot-chart-summary").textContent).toBe("10 total · 4 done · 6 left");
  });
});

describe("CopilotAnswer sources and cards", () => {
  const results = [
    result({
      id: "r1",
      result: {
        work_items: [
          { id: "i1", identifier: "OWNIT-12", name: "Rename the billing plan", priority: "high", state_name: "Todo" },
        ],
      },
      arguments: { project_id: "p1" },
    }),
    result({
      id: "r2",
      tool: "aggregate_work_items",
      result: {
        group_by: "priority",
        metric: "count",
        groups: [
          { key: "high", name: "high", count: 2 },
          { key: "low", name: "low", count: 1 },
        ],
      },
      arguments: { project_id: "p1" },
    }),
  ];

  it("lists every entity the answer used, always visible", () => {
    render(
      <CopilotAnswer
        workspaceSlug="acme"
        results={results}
        surfaces={{ richResults: true, sources: true }}
        onChangeWorkItemState={vi.fn()}
      />
    );

    const sources = screen.getByTestId("copilot-sources");
    // The sources are their own section, not behind the "Looked up N things" toggle.
    expect(sources.textContent).toContain("Sources");
    const link = within(sources).getByTestId("copilot-source-link");
    expect(link.textContent).toBe("OWNIT-12");
    expect(attr(link, "href")).toBe("/acme/projects/p1/issues/i1");
  });

  it("renders a card and a chart together", () => {
    render(
      <CopilotAnswer
        workspaceSlug="acme"
        results={results}
        surfaces={{ richResults: true, sources: true }}
        onChangeWorkItemState={vi.fn()}
      />
    );
    const answer = screen.getByTestId("copilot-answer");
    expect(within(answer).getByTestId("copilot-work-item-card").textContent).toContain("OWNIT-12");
    // Two priority categories read as slices, drawn by the pie chart.
    expect(attr(within(answer).getByTestId("copilot-chart"), "data-chart-kind")).toBe("pie");
    expect(within(answer).getByTestId("pie-chart").textContent).toBe("high=2,low=1");
  });

  it("renders nothing but sources when cards and charts are off", () => {
    render(
      <CopilotAnswer
        workspaceSlug="acme"
        results={results}
        surfaces={{ richResults: false, sources: true }}
        onChangeWorkItemState={vi.fn()}
      />
    );
    expect(screen.queryByTestId("copilot-work-item-card")).toBeNull();
    expect(screen.queryByTestId("copilot-chart")).toBeNull();
    expect(screen.getByTestId("copilot-sources")).toBeTruthy();
  });

  it("renders plain text only when every surface is off", () => {
    const { container } = render(
      <CopilotAnswer
        workspaceSlug="acme"
        results={results}
        surfaces={{ richResults: false, sources: false }}
        onChangeWorkItemState={vi.fn()}
      />
    );
    expect(container.innerHTML).toBe("");
  });
});
