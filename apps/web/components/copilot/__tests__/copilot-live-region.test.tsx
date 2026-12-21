/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { TCopilotTurn } from "@/store/copilot.store";
import {
  copilotAnnouncement,
  CopilotLiveRegion,
  snapshotTurns,
  type TCopilotTurnSnapshot,
} from "../copilot-live-region";
import { t } from "./test-i18n";

vi.mock("@plane/i18n", async () => await import("./test-i18n").then((module) => module.default));

const snap = (
  id: string,
  role: "user" | "assistant",
  state: string,
  pendingActionIds: string[] = []
): TCopilotTurnSnapshot => ({
  id,
  role,
  state,
  pendingActionIds,
});

const turn = (
  id: string,
  role: "user" | "assistant",
  state: string,
  actions: { id: string; status: string }[] = []
): TCopilotTurn => ({ id, role, state, actions }) as unknown as TCopilotTurn;

describe("copilotAnnouncement", () => {
  it("announces a finished answer once", () => {
    const before = [snap("a1", "assistant", "streaming")];
    const after = [snap("a1", "assistant", "complete")];
    expect(copilotAnnouncement(before, after, t)).toBe("Copilot answered.");
  });

  it("ignores streaming token deltas (content is not part of the snapshot)", () => {
    const before = [snap("a1", "assistant", "streaming")];
    const after = [snap("a1", "assistant", "streaming")];
    expect(copilotAnnouncement(before, after, t)).toBeNull();
  });

  it("announces a newly-requested approval", () => {
    expect(
      copilotAnnouncement([snap("a1", "assistant", "streaming")], [snap("a1", "assistant", "streaming", ["card-1"])], t)
    ).toBe("1 approval waiting.");
  });

  it("pluralises several waiting approvals", () => {
    const after = [snap("a1", "assistant", "streaming", ["card-1", "card-2"])];
    expect(copilotAnnouncement([snap("a1", "assistant", "streaming")], after, t)).toBe("2 approvals waiting.");
  });

  it("does not re-announce an approval that was already announced", () => {
    const before = [snap("a1", "assistant", "streaming", ["card-1"])];
    const after = [snap("a1", "assistant", "complete", ["card-1"])];
    // The approval was announced when it arrived; only the answer is new here.
    expect(copilotAnnouncement(before, after, t)).toBe("Copilot answered.");
  });

  it("ignores an assistant turn that was never streaming (e.g. a loaded history)", () => {
    // A turn that appears already-complete must not be announced on load.
    expect(copilotAnnouncement([], [snap("a1", "assistant", "complete")], t)).toBeNull();
  });

  it("announces an error", () => {
    expect(copilotAnnouncement([snap("a1", "assistant", "streaming")], [snap("a1", "assistant", "error")], t)).toBe(
      "The copilot could not respond."
    );
  });
});

describe("CopilotLiveRegion", () => {
  it("is a polite status region that starts empty", () => {
    render(<CopilotLiveRegion turns={[]} />);
    const region = screen.getByTestId("copilot-live-region");
    expect(region.getAttribute("aria-live")).toBe("polite");
    expect(region.textContent).toBe("");
  });

  it("announces a finished answer, not the streaming tokens before it", () => {
    const { rerender } = render(<CopilotLiveRegion turns={[]} />);
    const region = screen.getByTestId("copilot-live-region");

    rerender(<CopilotLiveRegion turns={[turn("a1", "assistant", "streaming")]} />);
    expect(region.textContent).toBe("");

    rerender(<CopilotLiveRegion turns={[turn("a1", "assistant", "complete")]} />);
    expect(region.textContent).toBe("Copilot answered.");
  });

  it("announces a new approval request", () => {
    const { rerender } = render(<CopilotLiveRegion turns={[]} />);
    const region = screen.getByTestId("copilot-live-region");

    rerender(
      <CopilotLiveRegion turns={[turn("a1", "assistant", "streaming", [{ id: "card-1", status: "waiting" }])]} />
    );
    expect(region.textContent).toBe("1 approval waiting.");
  });
});

describe("snapshotTurns", () => {
  it("collects only waiting action ids", () => {
    const turns = [
      turn("a1", "assistant", "streaming", [
        { id: "card-1", status: "waiting" },
        { id: "card-2", status: "approved" },
        { id: "card-3", status: "pending" },
      ]),
    ];
    expect(snapshotTurns(turns)).toEqual([
      { id: "a1", role: "assistant", state: "streaming", pendingActionIds: ["card-1"] },
    ]);
  });
});
