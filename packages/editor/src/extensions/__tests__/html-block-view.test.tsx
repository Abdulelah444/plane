/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { act } from "react";
import { createRoot } from "react-dom/client";
import type { Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
// local imports
import { HTML_BLOCK_MESSAGE_KEY } from "../data-block/sandbox";
import { HTML_BLOCK_MAX_HEIGHT, HtmlBlock } from "../data-block/html-block";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let container: HTMLDivElement;
let root: Root;

const render = (html: string) => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  act(() => {
    root.render(<HtmlBlock data={{ kind: "htmlBlock", html }} editable onChange={() => {}} onDelete={() => {}} />);
  });
  return container;
};

/** The frame is in the DOM; its contentWindow is what a message must come from. */
const frame = () => container.querySelector("iframe") as HTMLIFrameElement;

/** Dispatch a message the way the frame would, with a controllable source. */
const post = (data: unknown, source: MessageEventSource | null) => {
  const event = new MessageEvent("message", { data });
  Object.defineProperty(event, "source", { value: source });
  act(() => {
    window.dispatchEvent(event);
  });
};

beforeEach(() => {
  document.documentElement.removeAttribute("data-theme");
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
});

describe("html block: error surface", () => {
  it("shows a strip when the frame reports an error, without unmounting it", () => {
    render("<p>x</p>");
    const element = frame();
    post({ [HTML_BLOCK_MESSAGE_KEY]: true, error: "boom" }, element.contentWindow);
    expect(container.textContent).toContain("This visual failed to load");
    expect(container.textContent).toContain("boom");
    expect(container.querySelector("iframe")).not.toBeNull();
  });

  it("ignores an error from somewhere other than its own frame", () => {
    render("<p>x</p>");
    // Any window other than this block's frame must not paint an error.
    post({ [HTML_BLOCK_MESSAGE_KEY]: true, error: "from elsewhere" }, window as unknown as MessageEventSource);
    expect(container.textContent).not.toContain("This visual failed to load");
  });
});

describe("html block: honest height cap", () => {
  it("caps the frame and offers Expand past the cap", () => {
    render("<p>x</p>");
    const element = frame();
    post({ [HTML_BLOCK_MESSAGE_KEY]: true, height: 5000 }, element.contentWindow);
    expect(frame().style.height).toBe(`${HTML_BLOCK_MAX_HEIGHT}px`);
    expect(container.textContent).toContain("Expand");
  });

  it("lifts the cap for this block when expanded", () => {
    render("<p>x</p>");
    post({ [HTML_BLOCK_MESSAGE_KEY]: true, height: 5000 }, frame().contentWindow);
    const expand = Array.from(container.querySelectorAll("button")).find((button) =>
      button.textContent?.includes("Expand")
    );
    expect(expand).toBeDefined();
    act(() => expand?.click());
    expect(parseInt(frame().style.height, 10)).toBeGreaterThan(HTML_BLOCK_MAX_HEIGHT);
  });
});

describe("html block: theme", () => {
  it("follows the app's theme into the frame", () => {
    document.documentElement.setAttribute("data-theme", "dark");
    render("<p>x</p>");
    expect(frame().getAttribute("srcdoc")).toContain('data-plane-theme="dark"');
  });
});
