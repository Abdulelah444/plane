/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useRef, useState } from "react";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

vi.mock("@plane/i18n", async () => await import("../../__tests__/test-i18n").then((module) => module.default));

vi.mock("../use-copilot-mentions", () => ({
  useCopilotMentions: () => [
    { kind: "work_item", id: "wi-1", title: "Login", label: "OWNIT-12" },
    { kind: "page", id: "pg-1", title: "API spec" },
  ],
}));

import { CopilotComposer } from "../copilot-composer";
import type { TCopilotMention } from "../mentions";

const placeholder = "Ask the copilot, paste text, or drop a file…";

function Harness(props: { enabled?: boolean }) {
  const [value, setValue] = useState("");
  const [mentions, setMentions] = useState<TCopilotMention[]>([]);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  return (
    <CopilotComposer
      workspaceSlug="acme"
      value={value}
      onChange={setValue}
      inputRef={inputRef}
      mentions={mentions}
      onAddMention={(mention) => setMentions((current) => [...current, mention])}
      onRemoveMention={(key) => setMentions((current) => current.filter((item) => `${item.kind}:${item.id}` !== key))}
      enabled={props.enabled ?? true}
      onSubmit={vi.fn()}
    />
  );
}

describe("CopilotComposer", () => {
  it("expands a slash command into its prompt template on Enter", async () => {
    const user = userEvent.setup();
    render(<Harness />);

    const textarea = screen.getByPlaceholderText(placeholder);
    await user.click(textarea);
    await user.keyboard("/sum");

    // The command picker narrows to the matching command.
    const options = screen.getAllByTestId("copilot-command-option");
    expect(options).toHaveLength(1);

    await user.keyboard("{Enter}");
    expect((textarea as HTMLTextAreaElement).value).toBe("Summarize the current screen and suggest next steps.");
    // Selection closes the picker.
    expect(screen.queryByTestId("copilot-command-option")).toBeNull();
  });

  it("filters the command list as the query narrows", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    const textarea = screen.getByPlaceholderText(placeholder);
    await user.click(textarea);
    await user.keyboard("/");

    expect(screen.getAllByTestId("copilot-command-option")).toHaveLength(7);

    await user.keyboard("tri");
    expect(screen.getAllByTestId("copilot-command-option")).toHaveLength(1);
    expect(screen.getByText("/triage")).toBeTruthy();
  });

  it("inserts a mention token and shows it as a chip", async () => {
    const user = userEvent.setup();
    render(<Harness />);

    const textarea = screen.getByPlaceholderText(placeholder);
    await user.click(textarea);
    await user.keyboard("@");

    const options = screen.getAllByTestId("copilot-mention-option");
    expect(options).toHaveLength(2);

    // Enter picks the first (most-specific) mention.
    await user.keyboard("{Enter}");
    expect((textarea as HTMLTextAreaElement).value).toBe("OWNIT-12");
    expect(screen.getByTestId("copilot-mention-chips")).toBeTruthy();
    expect(within(screen.getByTestId("copilot-mention-chips")).getByText("OWNIT-12")).toBeTruthy();

    // The chip can be removed, clearing the mention from the message's context.
    await user.click(screen.getByRole("button", { name: "Remove Login from the copilot context" }));
    expect(screen.queryByTestId("copilot-mention-chips")).toBeNull();
  });

  it("does not open a picker when the feature is disabled", async () => {
    const user = userEvent.setup();
    render(<Harness enabled={false} />);

    const textarea = screen.getByPlaceholderText(placeholder);
    await user.click(textarea);
    await user.keyboard("/sum");

    expect(screen.queryByTestId("copilot-command-option")).toBeNull();
    // Enter still submits rather than selecting a command.
    expect((textarea as HTMLTextAreaElement).value).toBe("/sum");
  });
});
