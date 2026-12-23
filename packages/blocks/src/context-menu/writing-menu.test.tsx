/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { render } from "@testing-library/react";
import type { TContextMenuItem } from "../context-menu";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { WritingMenu } from "./writing-menu";

// A minimal stand-in for Propel's menu parts: enough to see what the writing menu hands them.
vi.mock("@makeplane/propel/components/context-menu", () => ({
  ContextMenu: ({ children }: { children: React.ReactNode }) => <div data-testid="menu-root">{children}</div>,
  ContextMenuContent: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  ContextMenuSeparator: () => <hr data-testid="separator" />,
}));
vi.mock("./context-menu-item", () => ({
  ContextMenuItem: ({ item }: { item: { key: string; title?: string } }) => (
    <span data-testid={`row-${item.key}`}>{item.title}</span>
  ),
}));

const row = (key: string, title = key): TContextMenuItem => ({ key, title, action: vi.fn() });

function renderMenu(items: TContextMenuItem[], onBeforeOpen?: (event: MouseEvent) => void) {
  const parent = document.createElement("div");
  document.body.appendChild(parent);
  const parentRef = { current: parent };
  render(<WritingMenu parentRef={parentRef} items={items} onBeforeOpen={onBeforeOpen} />);
  return parent;
}

describe("WritingMenu", () => {
  beforeEach(() => {
    document.body.innerHTML = "";
  });

  it("draws the rows in the order it is given", () => {
    const parent = renderMenu([row("cut"), row("copy"), row("paste"), row("select-all")]);
    const rendered = Array.from(document.querySelectorAll("[data-testid^='row-']")).map((node) =>
      node.getAttribute("data-testid")
    );
    expect(rendered).toEqual(["row-cut", "row-copy", "row-paste", "row-select-all"]);
    parent.remove();
  });

  it("suppresses the browser's own menu and reports the right click before opening", () => {
    const onBeforeOpen = vi.fn();
    const parent = renderMenu([row("cut")], onBeforeOpen);
    const event = new MouseEvent("contextmenu", { bubbles: true, cancelable: true, clientX: 40, clientY: 80 });
    parent.dispatchEvent(event);
    expect(event.defaultPrevented).toBe(true);
    expect(onBeforeOpen).toHaveBeenCalledTimes(1);
    expect(onBeforeOpen.mock.calls[0][0].clientX).toBe(40);
    parent.remove();
  });

  it("sets the caller's own rows apart from the clipboard rows", () => {
    const parent = renderMenu([row("cut"), row("copy"), row("paste"), row("select-all"), row("ask-copilot")]);
    expect(document.querySelectorAll("[data-testid='separator']")).toHaveLength(1);
    parent.remove();
  });

  it("draws no separator when the caller appended nothing", () => {
    const parent = renderMenu([row("cut"), row("copy"), row("paste"), row("select-all")]);
    expect(document.querySelectorAll("[data-testid='separator']")).toHaveLength(0);
    parent.remove();
  });

  it("drops rows marked not to render", () => {
    const parent = renderMenu([row("cut"), { ...row("copy"), shouldRender: false }, row("select-all")]);
    expect(document.querySelector("[data-testid='row-copy']")).toBeNull();
    parent.remove();
  });
});
