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
import type { TDocumentSource } from "../data-block/document-url";
import { HTML_BLOCK_MAX_HEIGHT, HtmlBlock } from "../data-block/html-block";
import type { THtmlBlockData } from "../data-block/types";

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

const FILE_ID = "4c1f4f38-0000-4000-8000-000000000001";
const DOCUMENT_SOURCE = { workspaceSlug: "acme", projectId: "11111111-2222-3333-4444-555555555555" };

/** Render an HTML block with an explicit payload and document source. */
const renderWith = (data: THtmlBlockData, documentSource?: TDocumentSource) => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  act(() => {
    root.render(
      <HtmlBlock data={data} editable documentSource={documentSource} onChange={() => {}} onDelete={() => {}} />
    );
  });
  return container;
};

describe("html block: where the document comes from", () => {
  it("an inline document is shown from srcDoc", () => {
    render("<p>inline</p>");
    expect(frame().getAttribute("srcdoc")).toContain("inline");
    expect(frame().getAttribute("src")).toBeNull();
  });

  it("a Vault reference is loaded from its served document URL, never a blob: URL", () => {
    renderWith({ kind: "htmlBlock", html: "", ref: `vault:${FILE_ID}` }, DOCUMENT_SOURCE);

    const src = frame().getAttribute("src") ?? "";
    // The frame loads the document on its own origin, which is what lets it
    // navigate its own #fragment (a blob: URL cannot). Not srcdoc, not blob:.
    expect(src).toContain(
      `/api/workspaces/acme/projects/${DOCUMENT_SOURCE.projectId}/vault/files/${FILE_ID}/document/`
    );
    expect(src.startsWith("blob:")).toBe(false);
    expect(frame().getAttribute("srcdoc")).toBeNull();
  });

  it("never hands the app's origin to the frame", () => {
    renderWith({ kind: "htmlBlock", html: "", ref: `vault:${FILE_ID}` }, DOCUMENT_SOURCE);
    const sandbox = frame().getAttribute("sandbox") ?? "";
    expect(sandbox).toContain("allow-scripts");
    expect(sandbox).not.toContain("allow-same-origin");
  });

  it("a reference with no project says so instead of drawing an empty frame", () => {
    renderWith({ kind: "htmlBlock", html: "", ref: `vault:${FILE_ID}` });
    expect(container.querySelector("iframe")).toBeNull();
    expect(container.textContent).toContain("stored in the project Vault");
  });

  it("a malformed reference is not turned into a URL", () => {
    renderWith({ kind: "htmlBlock", html: "", ref: "vault:../../etc/passwd" }, DOCUMENT_SOURCE);
    expect(container.querySelector("iframe")).toBeNull();
  });

  it("saving source replaces a reference rather than leaving two sources", () => {
    let saved: THtmlBlockData | null = null;
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
    act(() => {
      root.render(
        <HtmlBlock
          data={{ kind: "htmlBlock", html: "", ref: `vault:${FILE_ID}` }}
          editable
          documentSource={DOCUMENT_SOURCE}
          onChange={(next) => {
            saved = next;
          }}
          onDelete={() => {}}
        />
      );
    });
    const viewSource = Array.from(container.querySelectorAll("button")).find((button) =>
      button.textContent?.includes("View source")
    );
    act(() => viewSource?.click());
    const textarea = container.querySelector("textarea") as HTMLTextAreaElement;
    act(() => {
      const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set;
      setter?.call(textarea, "<p>typed</p>");
      textarea.dispatchEvent(new Event("input", { bubbles: true }));
    });
    const save = Array.from(container.querySelectorAll("button")).find((button) =>
      button.textContent?.includes("Save HTML")
    );
    act(() => save?.click());

    expect(saved).not.toBeNull();
    expect(saved!.html).toBe("<p>typed</p>");
    expect(saved!.ref).toBeUndefined();
  });
});
