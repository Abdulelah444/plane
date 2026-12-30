/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

// jsdom leaves pointer capture unimplemented; the launcher's drag handlers call it.
function stubElementMethod(name: string, value: () => unknown) {
  const proto = Element.prototype as unknown as Record<string, unknown>;
  if (typeof proto[name] === "function") return;
  proto[name] = value;
}

stubElementMethod("hasPointerCapture", () => false);
stubElementMethod("setPointerCapture", () => undefined);
stubElementMethod("releasePointerCapture", () => undefined);
stubElementMethod("scrollIntoView", () => undefined);
// jsdom implements neither Element.scrollTo nor window.matchMedia.
stubElementMethod("scrollTo", () => undefined);
stubElementMethod("getAnimations", () => []);
// jsdom has no ResizeObserver (floating menus observe their anchor with it).
if (typeof window !== "undefined" && typeof window.ResizeObserver === "undefined") {
  class ResizeObserverStub {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  Object.defineProperty(window, "ResizeObserver", { writable: true, value: ResizeObserverStub });
  Object.defineProperty(globalThis, "ResizeObserver", { writable: true, value: ResizeObserverStub });
}
if (typeof window !== "undefined" && typeof window.matchMedia !== "function") {
  Object.defineProperty(window, "matchMedia", {
    writable: true,
    value: (query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addListener: () => undefined,
      removeListener: () => undefined,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
      dispatchEvent: () => false,
    }),
  });
}

afterEach(() => {
  cleanup();
});
