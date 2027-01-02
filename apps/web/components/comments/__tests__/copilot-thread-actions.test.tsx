/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@plane/i18n", async () => await import("../../copilot/__tests__/test-i18n").then((module) => module.default));

const store = vi.hoisted(() => ({
  focus: vi.fn(),
  surfaces: { inlineEntries: true, comments: true },
}));

vi.mock("@/hooks/store/use-copilot", () => ({ useCopilot: () => store }));

import { CommentThreadCopilotActions } from "../copilot-thread-actions";

describe("CommentThreadCopilotActions", () => {
  beforeEach(() => {
    store.surfaces.inlineEntries = true;
    store.focus.mockClear();
  });

  it("offers Summarise thread and Draft reply on a non-empty thread", () => {
    render(<CommentThreadCopilotActions lines={["Ada: can we ship?", "Grace: yes, Friday."]} subject="OWNIT-12" />);

    expect(screen.getByTestId("comment-thread-summarize").textContent).toContain("Summarize thread");
    expect(screen.getByTestId("comment-thread-draft-reply").textContent).toContain("Draft reply");
  });

  it("asks the copilot to summarise this thread", async () => {
    const user = userEvent.setup();
    render(<CommentThreadCopilotActions lines={["Ada: can we ship?"]} subject="OWNIT-12" />);

    await user.click(screen.getByTestId("comment-thread-summarize"));

    expect(store.focus).toHaveBeenCalledTimes(1);
    expect(String(store.focus.mock.calls[0][0])).toContain("decision");
  });

  it("asks the copilot to draft a reply in my voice", async () => {
    const user = userEvent.setup();
    render(<CommentThreadCopilotActions lines={["Ada: can we ship?"]} subject="OWNIT-12" />);

    await user.click(screen.getByTestId("comment-thread-draft-reply"));

    expect(String(store.focus.mock.calls[0][0])).toContain("my voice");
  });

  it("renders nothing when the inline entry points are switched off", () => {
    store.surfaces.inlineEntries = false;
    render(<CommentThreadCopilotActions lines={["Ada: can we ship?"]} subject="OWNIT-12" />);

    expect(screen.queryByTestId("comment-thread-copilot-actions")).toBeNull();
    store.surfaces.inlineEntries = true;
  });

  it("renders nothing when help with comments is switched off", () => {
    store.surfaces.comments = false;
    render(<CommentThreadCopilotActions lines={["Ada: can we ship?"]} subject="OWNIT-12" />);

    expect(screen.queryByTestId("comment-thread-copilot-actions")).toBeNull();
    store.surfaces.comments = true;
  });

  it("renders nothing for an empty thread", () => {
    render(<CommentThreadCopilotActions lines={[]} subject="OWNIT-12" />);

    expect(screen.queryByTestId("comment-thread-copilot-actions")).toBeNull();
  });
});
