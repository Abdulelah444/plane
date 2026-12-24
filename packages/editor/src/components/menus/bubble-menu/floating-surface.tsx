/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

/*
 * The editor's floating surfaces, portalled out of the document.
 *
 * The selection toolbar and everything it opens used to be children of the editor's
 * container. A table cell (or a card, or the editor's own scroll box) has `overflow` and
 * a stacking context of its own, so the bar and the AI dropdown were clipped by it and
 * drawn under the text: only a sliver showed past the toolbar.
 *
 * Now they render into `document.body` through a portal, at one named layer, positioned
 * with floating-ui against the selection itself: flip above or below, shift to stay in
 * the viewport, and re-run on scroll and resize. The caret's rectangle is the reference,
 * so the anchor follows the text when the page moves.
 *
 * The layer scale is the app's (see `LAYER`): above the editor, tables, sticky headers,
 * side panels and the docked Copilot (`z-50`), below modals and toasts (`z-60`+). Nothing
 * here uses a bare z-index number.
 */

import { autoUpdate, computePosition, flip, offset, shift, size } from "@floating-ui/dom";
import type { VirtualElement } from "@floating-ui/dom";
import { useLayoutEffect, useMemo, useState } from "react";
import { createPortal } from "react-dom";

/**
 * The layer scale every floating surface on this branch uses. Tailwind cannot build a
 * class from a variable, so the class names live next to the numbers they mean, and this
 * list is the single place that decides which number a surface sits at.
 */
export const LAYER = {
  /**
   * Above editor content, tables, sticky headers (z-40), side panels, Base UI's own popovers
   * and menus (z-50) and the docked Copilot (z-50). The selection bar lives here, so every
   * Base UI dropdown that opens *from* it (node type, link, colour) is above it.
   */
  editorFloat: "z-[55]",
  /** The AI dropdown and other panels the bar opens: above the bar, below modals. */
  editorPopover: "z-[56]",
  /** Modals and dialogs, which a floating surface must never cover. */
  modal: "z-[60]",
  /** Toasts: always last. */
  toast: "z-[70]",
} as const;

// The two documented Base UI layers on this app's scale, so a reader can compare them:
// Propel's positioner (`z-50`) and its toast viewport (`z-60`). LAYER.editorFloat sits
// above the first and below the second, which is the order the brief asks for.

/** How far a floating surface stays from every viewport edge. */
export const FLOAT_MARGIN = 8;

export type TScreenRect = { left: number; top: number; right: number; bottom: number };

const virtualFrom = (read: () => TScreenRect): VirtualElement => ({
  getBoundingClientRect: () => {
    const rect = read();
    return {
      ...rect,
      x: rect.left,
      y: rect.top,
      width: Math.max(1, rect.right - rect.left),
      height: Math.max(1, rect.bottom - rect.top),
    };
  },
});

/** The selection's rectangle, read fresh every time floating-ui asks (so it follows the text). */
export const selectionReference = (
  editor: {
    state: { selection: { empty: boolean; from: number; to: number } };
    view: { coordsAtPos: (pos: number) => TScreenRect };
  },
  fallback?: TScreenRect | null
): VirtualElement | null =>
  virtualFrom(() => selectionRect(editor, fallback) ?? { left: 0, top: 0, right: 0, bottom: 0 });

/** The selection's on-screen rectangle right now, or null when there is nothing selected. */
export const selectionRect = (
  editor: {
    state: { selection: { empty: boolean; from: number; to: number } };
    view: { coordsAtPos: (pos: number) => TScreenRect };
  },
  fallback?: TScreenRect | null
): TScreenRect | null => {
  const { selection } = editor.state;
  if (selection.empty) return fallback ?? null;
  const start = editor.view.coordsAtPos(selection.from);
  const end = editor.view.coordsAtPos(selection.to);
  return {
    left: Math.min(start.left, end.left),
    top: Math.min(start.top, end.top),
    right: Math.max(start.right, end.right),
    bottom: Math.max(start.bottom, end.bottom),
  };
};

/** One position computation: write it to the element and hand it back. */
async function place(
  reference: VirtualElement,
  floating: HTMLElement,
  placement: "top" | "bottom",
  gap: number
): Promise<TFloatPosition> {
  const {
    x,
    y,
    placement: chosen,
  } = await computePosition(reference, floating, {
    placement,
    strategy: "fixed",
    middleware: [
      offset(gap),
      flip({ padding: FLOAT_MARGIN }),
      // `crossAxis: true` shifts a surface that is off screen back into view; without it a
      // bar anchored below the window stays below it, which is the bug this fixes.
      shift({ padding: FLOAT_MARGIN, crossAxis: true }),
      // Never taller than the room it has: whatever opens here scrolls inside itself.
      size({
        padding: FLOAT_MARGIN,
        apply({ availableHeight, elements }) {
          elements.floating.style.maxHeight = `${Math.max(160, availableHeight)}px`;
        },
      }),
    ],
  });
  floating.style.left = `${x}px`;
  floating.style.top = `${y}px`;
  floating.dataset.floatPlaced = "true";
  return { x, y, placement: chosen };
}

export type TFloatPosition = { x: number; y: number; placement: string };

/**
 * Positioning for one floating surface.
 *
 * `placement` is the preferred side; floating-ui flips it when the space is short and
 * shifts it to stay `FLOAT_MARGIN` inside the viewport, re-running on scroll and resize.
 *
 * When the selection leaves the window entirely, the bar hides (a menu anchored to text
 * nobody can see is a trap); it comes back as soon as the text does.
 *
 */
/** Whether the selection's rectangle overlaps the window at all. */
export const isOnScreen = (rect: TScreenRect): boolean =>
  rect.bottom > 0 && rect.top < window.innerHeight && rect.right > 0 && rect.left < window.innerWidth;

/**
 * Whether the selection is close enough to the window for its bar to be useful: on screen,
 * or just past an edge. Text a screenful away has no bar (an anchor nobody can see).
 */
export const isNearWindow = (rect: TScreenRect): boolean => {
  const slack = Math.round(window.innerHeight * 0.5);
  return (
    rect.bottom > -slack &&
    rect.top < window.innerHeight + slack &&
    rect.right > -slack &&
    rect.left < window.innerWidth + slack
  );
};

export function useFloatingSurface(params: {
  open: boolean;
  reference: VirtualElement | null;
  placement?: "top" | "bottom";
  gap?: number;
}) {
  const { open, reference, placement = "top", gap = 8 } = params;
  const [position, setPosition] = useState<TFloatPosition | null>(null);
  const [floating, setFloating] = useState<HTMLElement | null>(null);

  useLayoutEffect(() => {
    if (!open || !reference || !floating) return;
    let alive = true;
    const update = async () => {
      const next = await place(reference, floating, placement, gap);
      if (alive) setPosition(next);
    };
    // Positioned once before the watch starts, so the surface never paints at 0,0; then on
    // every scroll and resize (autoUpdate), so it travels with the text it is anchored to.
    update();
    const cancel = autoUpdate(reference, floating, update);
    return () => {
      alive = false;
      cancel();
    };
  }, [open, reference, floating, placement, gap]);

  return { position, setFloating };
}

/**
 * Portals a floating surface to `document.body`, so no ancestor's overflow or stacking
 * context can clip or cover it. The wrapper is the box floating-ui positions (fixed, so the
 * coordinates are viewport coordinates), and it is transparent until it has been placed.
 */
export function FloatingSurface({
  open,
  children,
  className,
  layer = LAYER.editorFloat,
  position,
  setFloating,
  testId,
}: {
  open: boolean;
  children: React.ReactNode;
  className?: string;
  layer?: string;
  position: TFloatPosition | null;
  setFloating: (element: HTMLElement | null) => void;
  testId?: string;
}) {
  // The element the portal renders into never changes; only its contents do.
  const host = useMemo(() => (typeof document === "undefined" ? null : document.body), []);
  if (!open || !host) return null;
  return createPortal(
    <div
      ref={setFloating}
      data-testid={testId}
      data-float-placement={position?.placement}
      data-layer={layer}
      data-open={open ? "true" : "false"}
      className={["fixed top-0 left-0 w-max max-w-[calc(100vw-16px)]", layer, className].filter(Boolean).join(" ")}
      style={position ? { left: position.x, top: position.y } : { visibility: "hidden" }}
    >
      {children}
    </div>,
    host
  );
}

/** A phone's bottom sheet: portalled the same way, pinned to the bottom of the window. */
export function FloatingSheet({
  open,
  children,
  testId,
  layer = LAYER.modal,
}: {
  open: boolean;
  children: React.ReactNode;
  testId?: string;
  layer?: string;
}) {
  const host = useMemo(() => (typeof document === "undefined" ? null : document.body), []);
  if (!open || !host) return null;
  return createPortal(
    <div
      data-testid={testId}
      className={`fixed inset-x-0 bottom-0 ${layer} flex justify-center px-2`}
      style={{ paddingBottom: "calc(0.5rem + env(safe-area-inset-bottom))" }}
    >
      <div className="w-full max-w-[calc(100vw-1rem)]">{children}</div>
    </div>,
    host
  );
}
