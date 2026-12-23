/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router";
// local imports
import { CopilotMarkdown } from "../copilot-markdown";
import { visualFences, visualFromFence } from "../copilot-visual-place";

// The panel's Place menu reads the copilot and place stores; these tests are
// about what the *markdown* draws, so the menu is a stand-in marker.
vi.mock("../copilot-visual-place-menu", () => ({
  CopilotVisualPlace: ({ source }: { source: { kind: string } }) => (
    <span data-testid="visual-place">place-{source.kind}</span>
  ),
}));

const renderAnswer = (content: string, visuals?: { kind: "mermaid" | "html"; index: number; caption?: string }[]) =>
  render(
    <MemoryRouter initialEntries={["/acme"]}>
      <CopilotMarkdown content={content} workspaceSlug="acme" projectIdentifiers={["PROJ"]} visuals={visuals} />
    </MemoryRouter>
  );

describe("the fence classifier", () => {
  it("reads a mermaid fence and the line above it as its caption", () => {
    const fences = visualFences("Here it is.\n\n**The happy path**\n\n```mermaid\nflowchart TD\n  a --> b\n```");
    expect(fences).toEqual([
      { language: "mermaid", code: "flowchart TD\n  a --> b", index: 0, caption: "The happy path" },
    ]);
  });

  it("never promotes other code, an unclosed fence or an empty one", () => {
    expect(visualFences("```ts\nconst x = 1;\n```")).toEqual([]);
    expect(visualFences("```mermaid\nflowchart TD")).toEqual([]);
    expect(visualFences("```mermaid\n\n```")).toEqual([]);
  });

  it("treats a mermaid fence of prose as the code it is", () => {
    expect(visualFromFence("draw me a box", "mermaid")).toBeNull();
    expect(visualFromFence("flowchart TD\n  a --> b", "mermaid")).toEqual({
      kind: "mermaid",
      diagram: "flowchart TD\n  a --> b",
    });
  });
});

describe("CopilotMarkdown visuals", () => {
  it("draws a mermaid fence as a diagram in the host page, with its Place menu", () => {
    const { container } = renderAnswer("The flow:\n\n```mermaid\nflowchart TD\n  a --> b\n```");
    expect(screen.getByTestId("visual-preview-mermaid")).toBeTruthy();
    expect(screen.getByTestId("visual-place").textContent).toBe("place-mermaid");
    // A diagram is host-document SVG, not a frame — and never shown as code.
    expect(container.querySelector("iframe")).toBeNull();
    expect(screen.queryByText(/flowchart TD/)).toBeNull();
  });

  it("draws an html fence only inside the sandboxed frame", () => {
    const { container } = renderAnswer("```html\n<!doctype html><p>hello</p>\n```");
    const frame = container.querySelector("iframe");
    expect(frame).not.toBeNull();
    // The opaque-origin guarantee: scripts run, same-origin never.
    expect(frame?.getAttribute("sandbox")).toContain("allow-scripts");
    expect(frame?.getAttribute("sandbox")).not.toContain("allow-same-origin");
    expect(frame?.getAttribute("srcdoc")).toContain("hello");
    // The document is the frame's srcdoc and nothing else: no element of it is
    // parsed into the chat's page, where its content would be the app's own DOM.
    expect(container.querySelector("p")).toBeNull();
    expect(screen.getByTestId("visual-place").textContent).toBe("place-html");
  });

  it("a fence holding a script never runs in the chat DOM", () => {
    const script = "window.__chatVisualExecuted = true;";
    const { container } = renderAnswer(`\`\`\`html\n<script>${script}</script><p>x</p>\n\`\`\``);
    // The script text rides in the frame's srcdoc only…
    const frame = container.querySelector("iframe");
    expect(frame?.getAttribute("srcdoc")).toContain(script);
    // …and there is no script element anywhere in the chat's document.
    expect(container.querySelector("script")).toBeNull();
    expect((window as unknown as { __chatVisualExecuted?: boolean }).__chatVisualExecuted).toBeUndefined();
  });

  it("keeps ordinary code a copyable block", () => {
    const { container } = renderAnswer("```ts\nconst x = 1;\n```");
    expect(container.querySelector("iframe")).toBeNull();
    expect(screen.queryByTestId("visual-preview-mermaid")).toBeNull();
    expect(container.querySelector("pre")?.textContent).toContain("const x = 1;");
    expect(screen.getByText("Copy")).toBeTruthy();
  });

  it("uses the server's caption for the drawing when a message is reloaded", () => {
    renderAnswer("```mermaid\nflowchart TD\n  a --> b\n```", [
      { kind: "mermaid", index: 0, caption: "From the server" },
    ]);
    expect(screen.getByTestId("visual-preview-mermaid").textContent).toContain("From the server");
  });

  it("gives each drawing its own fence's caption when an answer has two", () => {
    renderAnswer(
      "First\n\n```mermaid\nflowchart TD\n  a --> b\n```\n\nSecond\n\n```mermaid\nsequenceDiagram\n  a->>b: hi\n```"
    );
    const figures = screen.getAllByTestId("visual-preview-mermaid");
    expect(figures).toHaveLength(2);
    expect(figures[0].textContent).toContain("First");
    expect(figures[1].textContent).toContain("Second");
  });
});
