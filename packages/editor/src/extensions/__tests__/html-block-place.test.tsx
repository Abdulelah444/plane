/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { act } from "react";
import { createRoot } from "react-dom/client";
import type { Root } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";
// local imports
import { HtmlBlock } from "../data-block/html-block";
import type { IVisualPlacePort } from "../data-block/place-port";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let container: HTMLDivElement | undefined;
let root: Root | undefined;

const mount = (place: IVisualPlacePort) => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  act(() => {
    root?.render(
      <HtmlBlock
        data={{ kind: "htmlBlock", html: "<!doctype html><p>dashboard</p>", caption: "A dashboard" }}
        editable
        onChange={() => {}}
        onDelete={() => {}}
        place={place}
      />
    );
  });
  return container;
};

const click = (testId: string) => {
  const button = container?.querySelector(`[data-testid="${testId}"]`) as HTMLButtonElement | null;
  expect(button).not.toBeNull();
  act(() => button?.click());
};

afterEach(() => {
  if (root) act(() => root?.unmount());
  root = undefined;
  container?.remove();
  container = undefined;
});

describe("html block: placing its document elsewhere", () => {
  it("places the same document into a new page, through the app's port", async () => {
    const place = vi.fn().mockResolvedValue({ ok: true, message: "Saved as a page." });
    mount({ place });
    click("html-block-place");
    click("html-block-place-page");
    await act(async () => {});
    expect(place).toHaveBeenCalledWith({
      source: { kind: "html", html: "<!doctype html><p>dashboard</p>", caption: "A dashboard" },
      target: "page",
      identifier: undefined,
    });
    expect(container?.textContent).toContain("Saved as a page.");
  });

  it("saves the document to the Vault", async () => {
    const place = vi.fn().mockResolvedValue({ ok: true, message: "Saved to the project Vault." });
    mount({ place });
    click("html-block-place");
    click("html-block-place-vault");
    await act(async () => {});
    expect(place).toHaveBeenCalledWith(expect.objectContaining({ target: "vault" }));
  });

  it("takes a work item identifier for the target", async () => {
    const place = vi.fn().mockResolvedValue({ ok: true, message: "Placed." });
    mount({ place });
    click("html-block-place");
    const input = container?.querySelector('input[aria-label="Work item identifier"]') as HTMLInputElement;
    act(() => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
      setter?.call(input, "PROJ-12");
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
    click("html-block-place-work-item");
    await act(async () => {});
    expect(place).toHaveBeenCalledWith(expect.objectContaining({ target: "work_item", identifier: "PROJ-12" }));
  });

  it("shows a failure instead of claiming success", async () => {
    const place = vi.fn().mockResolvedValue({ ok: false, error: "Only the owner can edit a private page" });
    mount({ place });
    click("html-block-place");
    click("html-block-place-page");
    await act(async () => {});
    const notice = container?.querySelector('[data-testid="html-block-place-notice"]');
    expect(notice?.textContent).toContain("Only the owner can edit a private page");
    expect(notice?.className).toContain("text-danger-primary");
  });

  it("offers no Place action when the surface cannot write", () => {
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
    act(() => {
      root?.render(
        <HtmlBlock data={{ kind: "htmlBlock", html: "<p>x</p>" }} editable onChange={() => {}} onDelete={() => {}} />
      );
    });
    expect(container.querySelector('[data-testid="html-block-place"]')).toBeNull();
  });
});
