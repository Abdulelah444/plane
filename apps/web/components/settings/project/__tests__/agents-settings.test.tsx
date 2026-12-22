/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { SWRConfig } from "swr";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { TProjectAgentSettings } from "@plane/types";
import { ProjectAgentsSettings } from "../agents-settings";

vi.mock(
  "@plane/i18n",
  async () => await import("../../../copilot/__tests__/test-i18n").then((module) => module.default)
);

const toast = vi.hoisted(() => vi.fn());
vi.mock("@plane/blocks/toast", () => ({ setToast: toast }));

const service = vi.hoisted(() => ({
  getProjectAgentSettings: vi.fn(),
  updateProjectAgentSettings: vi.fn(),
}));
vi.mock("@plane/services", () => ({
  AICopilotService: class {
    getProjectAgentSettings = service.getProjectAgentSettings;
    updateProjectAgentSettings = service.updateProjectAgentSettings;
  },
}));

const settings = (overrides: Partial<TProjectAgentSettings> = {}): TProjectAgentSettings => ({
  enabled: true,
  disabled: [],
  effective: {
    workspace: {
      agents_enabled: true,
      approval_policy: "admins_only",
      members_can_approve: false,
      members_can_create_rules: true,
      is_admin: true,
      is_member: true,
    },
    project: { project_id: "project-1", agents_enabled: true },
    personal: { suggest_only_agents: true, user_token_budget: null },
    agents: [],
    permissions: {
      can_approve: true,
      can_create_workspace: true,
      can_create_personal: true,
      can_manage_workspace_agents: true,
      can_manage_project_agents: true,
    },
  },
  thresholds: {
    similarity_cutoff: 0.82,
    triage_fields: ["priority", "duplicate"],
    stale_days: null,
    defaults: {
      similarity_cutoff: 0.82,
      triage_fields: ["priority", "labels", "assignee", "duplicate"],
      stale_days: 7,
    },
    triage_field_choices: ["priority", "labels", "assignee", "duplicate", "title", "description"],
    stale_days_range: { min: 1, max: 365 },
  },
  ...overrides,
});

const renderSettings = async (data = settings()) => {
  service.getProjectAgentSettings.mockResolvedValue(data);
  service.updateProjectAgentSettings.mockResolvedValue(data);
  // A fresh SWR cache per test, so one test's payload never leaks into the next.
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <ProjectAgentsSettings workspaceSlug="acme" projectId="project-1" />
    </SWRConfig>
  );
  await screen.findByTestId("project-agents-settings");
};

describe("ProjectAgentsSettings thresholds", () => {
  beforeEach(() => {
    cleanup();
    service.getProjectAgentSettings.mockReset();
    service.updateProjectAgentSettings.mockReset();
    toast.mockReset();
  });

  it("shows the cut-off as a percentage a person can read", async () => {
    await renderSettings();

    expect(screen.getByText("Duplicates and Intake triage")).toBeTruthy();
    expect(screen.getByTestId("project-agents-cutoff-value").textContent).toBe("82%");
    const slider = screen.getByTestId("project-agents-cutoff") as HTMLInputElement;
    expect(slider.value).toBe("82");
  });

  it("saves a new cut-off only once the slider is released", async () => {
    await renderSettings();
    const slider = screen.getByTestId("project-agents-cutoff");

    // Moving the slider re-renders the label but sends nothing yet.
    fireEvent.change(slider, { target: { value: "90" } });
    expect(screen.getByTestId("project-agents-cutoff-value").textContent).toBe("90%");
    expect(service.updateProjectAgentSettings).not.toHaveBeenCalled();

    fireEvent.mouseUp(slider);

    expect(service.updateProjectAgentSettings).toHaveBeenCalledWith("acme", "project-1", { similarity_cutoff: 0.9 });
  });

  it("does not save when the slider is released without moving", async () => {
    await renderSettings();

    fireEvent.mouseUp(screen.getByTestId("project-agents-cutoff"));

    expect(service.updateProjectAgentSettings).not.toHaveBeenCalled();
  });

  it("offers a way back to the shipped cut-off", async () => {
    await renderSettings(
      settings({
        thresholds: {
          ...settings().thresholds!,
          similarity_cutoff: 0.5,
        },
      })
    );

    await userEvent.click(screen.getByTestId("project-agents-cutoff-reset"));

    expect(service.updateProjectAgentSettings).toHaveBeenCalledWith("acme", "project-1", {
      similarity_cutoff: 0.82,
    });
  });

  it("toggles which fields triage suggests, keeping the rest", async () => {
    await renderSettings();

    // Labels is not currently suggested; switching it on keeps priority/duplicate.
    // (The API stores the set sorted, so compare as sets.)
    await userEvent.click(screen.getByTestId("project-agents-field-labels"));
    const sent = (service.updateProjectAgentSettings.mock.lastCall?.[2] ?? {}) as { triage_fields?: string[] };
    // Order is the API's business; the set is what matters.
    expect(sent.triage_fields).toHaveLength(3);
    expect(sent.triage_fields).toEqual(expect.arrayContaining(["duplicate", "labels", "priority"]));

    // Duplicate is suggested; switching it off leaves the rest alone.
    await userEvent.click(screen.getByTestId("project-agents-field-duplicate"));
    expect(service.updateProjectAgentSettings).toHaveBeenLastCalledWith("acme", "project-1", {
      triage_fields: ["priority"],
    });
  });

  it("names every field with a plain explanation", async () => {
    await renderSettings();

    expect(screen.getByText("Likely duplicate")).toBeTruthy();
    expect(screen.getByText(/Flag an existing work item that looks the same/)).toBeTruthy();
    expect(screen.getByText("Cleaned-up title")).toBeTruthy();
  });

  it("lets a member read the thresholds but not change them", async () => {
    const member = settings();
    member.effective.permissions.can_manage_project_agents = false;
    await renderSettings(member);

    expect(screen.getByTestId("project-agents-cutoff-value").textContent).toBe("82%");
    expect((screen.getByTestId("project-agents-cutoff") as HTMLInputElement).disabled).toBe(true);
    expect((screen.getByTestId("project-agents-field-labels") as HTMLInputElement).disabled).toBe(true);
    expect((screen.getByTestId("project-agents-stale-input") as HTMLInputElement).disabled).toBe(true);
  });
});

describe("ProjectAgentsSettings stale threshold", () => {
  beforeEach(() => {
    cleanup();
    service.getProjectAgentSettings.mockReset();
    service.updateProjectAgentSettings.mockReset();
    toast.mockReset();
  });

  it("shows the default when the project has never set one, and explains the definition", async () => {
    await renderSettings();

    const input = screen.getByTestId("project-agents-stale-input") as HTMLInputElement;
    expect(input.value).toBe("7");
    // One caption says what counts: started work, quiet days, default 7.
    const definition = screen.getByTestId("project-agents-stale-definition").textContent ?? "";
    expect(definition).toContain("started");
    expect(definition).toContain("7");
    // Nothing to reset to when it is already the default.
    expect(screen.queryByTestId("project-agents-stale-reset")).toBeNull();
  });

  it("shows the project's own threshold when it has one", async () => {
    await renderSettings({
      ...settings(),
      thresholds: { ...settings().thresholds!, stale_days: 21 },
    });

    expect((screen.getByTestId("project-agents-stale-input") as HTMLInputElement).value).toBe("21");
    expect(screen.getByTestId("project-agents-stale-reset")).toBeTruthy();
  });

  it("saves the days on blur, not on every keystroke", async () => {
    const user = userEvent.setup();
    await renderSettings();
    const input = screen.getByTestId("project-agents-stale-input");

    await user.clear(input);
    await user.type(input, "14");
    expect(service.updateProjectAgentSettings).not.toHaveBeenCalled();

    fireEvent.blur(input);

    expect(service.updateProjectAgentSettings).toHaveBeenCalledWith("acme", "project-1", { stale_days: 14 });
  });

  it("does not save when the field is left as it was", async () => {
    await renderSettings();

    fireEvent.blur(screen.getByTestId("project-agents-stale-input"));

    expect(service.updateProjectAgentSettings).not.toHaveBeenCalled();
  });

  it("ignores a value outside the allowed range and puts the saved one back", async () => {
    const user = userEvent.setup();
    await renderSettings();
    const input = screen.getByTestId("project-agents-stale-input");

    await user.clear(input);
    await user.type(input, "999");
    fireEvent.blur(input);

    expect(service.updateProjectAgentSettings).not.toHaveBeenCalled();
    expect((screen.getByTestId("project-agents-stale-input") as HTMLInputElement).value).toBe("7");
  });

  it("clears the project's own value back to the default when emptied", async () => {
    const user = userEvent.setup();
    await renderSettings({
      ...settings(),
      thresholds: { ...settings().thresholds!, stale_days: 21 },
    });
    const input = screen.getByTestId("project-agents-stale-input");

    await user.clear(input);
    fireEvent.blur(input);

    // Null drops the project's own value on the server, so it falls back to the default.
    expect(service.updateProjectAgentSettings).toHaveBeenCalledWith("acme", "project-1", { stale_days: null });
  });

  it("resets to the default from the reset button", async () => {
    await renderSettings({
      ...settings(),
      thresholds: { ...settings().thresholds!, stale_days: 21 },
    });

    await userEvent.click(screen.getByTestId("project-agents-stale-reset"));

    expect(service.updateProjectAgentSettings).toHaveBeenCalledWith("acme", "project-1", { stale_days: null });
  });
});
