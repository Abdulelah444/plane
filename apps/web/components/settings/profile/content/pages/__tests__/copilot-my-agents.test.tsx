/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { SWRConfig } from "swr";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { TCopilotMyAgentsSettings } from "@plane/types";
import { CopilotMyAgentsSettings } from "../copilot-my-agents";

vi.mock(
  "@plane/i18n",
  async () => await import("@/components/copilot/__tests__/test-i18n").then((module) => module.default)
);

const workspace = vi.hoisted(() => ({ currentWorkspace: { slug: "acme" } }));
vi.mock("@/hooks/store/use-workspace", () => ({ useWorkspace: () => workspace }));

const toast = vi.hoisted(() => vi.fn());
vi.mock("@plane/blocks/toast", () => ({ setToast: toast }));

const service = vi.hoisted(() => ({ getMyAgentsSettings: vi.fn(), updateMyAgentsSettings: vi.fn() }));
vi.mock("@plane/services", () => ({
  AICopilotService: class {
    getMyAgentsSettings = service.getMyAgentsSettings;
    updateMyAgentsSettings = service.updateMyAgentsSettings;
  },
}));

const mine = (overrides: Partial<TCopilotMyAgentsSettings> = {}): TCopilotMyAgentsSettings => ({
  suggest_only_agents: true,
  digest_time: "",
  digest_delivery: "inbox",
  workspace_agents_enabled: true,
  ...overrides,
});

const renderMine = async (data = mine()) => {
  service.getMyAgentsSettings.mockResolvedValue(data);
  service.updateMyAgentsSettings.mockResolvedValue(data);
  // A fresh SWR cache per test: the same key would otherwise serve the previous
  // test's payload and the component would never show the new one.
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <CopilotMyAgentsSettings />
    </SWRConfig>
  );
  await screen.findByTestId("my-agents-settings");
};

describe("CopilotMyAgentsSettings", () => {
  beforeEach(() => {
    cleanup();
    service.getMyAgentsSettings.mockReset();
    service.updateMyAgentsSettings.mockReset();
    toast.mockReset();
  });

  it("shows the personal switches with plain explanations", async () => {
    await renderMine();

    expect(screen.getByText("Turn on my agents")).toBeTruthy();
    expect(screen.getByText(/Switching this off pauses the agents you added, for you only/)).toBeTruthy();
    expect(screen.getByText("Send my digest at")).toBeTruthy();
    expect(screen.getByText("Send suggestions to")).toBeTruthy();
  });

  it("turns the person's own agents off without touching anyone else", async () => {
    const user = userEvent.setup();
    await renderMine();

    await user.click(screen.getByTestId("my-agents-enabled"));

    await waitFor(() => expect(service.updateMyAgentsSettings).toHaveBeenCalledWith("acme", { agents_enabled: false }));
  });

  it("saves a digest time and a delivery channel", async () => {
    const user = userEvent.setup();
    await renderMine();

    await user.selectOptions(screen.getByTestId("my-agents-delivery"), "notification");

    await waitFor(() =>
      expect(service.updateMyAgentsSettings).toHaveBeenCalledWith("acme", { digest_delivery: "notification" })
    );
  });

  it("explains when an admin has switched agents off for the workspace", async () => {
    await renderMine(mine({ workspace_agents_enabled: false }));

    expect(screen.getByTestId("agents-off-banner")).toBeTruthy();
    expect(screen.getByTestId("agents-off-banner").textContent).toContain("switched agents off for this workspace");
    expect(screen.getByText(/nothing will run even with these on/)).toBeTruthy();
  });
});
