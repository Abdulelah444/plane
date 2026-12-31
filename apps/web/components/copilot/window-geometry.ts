/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

/**
 * Device-local geometry for the Copilot's floating window and launcher.
 *
 * The window *mode* and *dock side* live on the server (per user, follows them
 * between devices); the *position and size* are per-device and live here, in
 * ``localStorage``. This split matches how the two are meant to behave: mode is
 * a preference, geometry is a local convenience.
 */

/** One floating-window rectangle in viewport coordinates. */
export type TCopilotWindowRect = {
  x: number;
  y: number;
  width: number;
  height: number;
};

/** One launcher anchor (a point the launcher is dragged to). */
export type TCopilotLauncherPoint = {
  x: number;
  y: number;
};

/** The launcher is nudged away from these page primary buttons so it never covers them. */
export const LAUNCHER_NUDGE_RADIUS = 64;

/** Minimums and defaults for the floating window, in px. */
export const FLOATING_MIN_WIDTH = 320;
export const FLOATING_MIN_HEIGHT = 240;
export const FLOATING_DEFAULT_WIDTH = 480;
export const FLOATING_DEFAULT_HEIGHT = 560;

const FLOATING_KEY = "plane:copilot:window-geometry";
const LAUNCHER_KEY = "plane:copilot:launcher-geometry";

/** Read a geometry value from localStorage, tolerating anything the browser holds. */
function readGeometry<T>(key: string, fallback: T): T {
  if (typeof window === "undefined") return fallback;
  try {
    const raw = window.localStorage.getItem(key);
    if (!raw) return fallback;
    return { ...fallback, ...(JSON.parse(raw) as Partial<T>) } as T;
  } catch {
    return fallback;
  }
}

function writeGeometry<T>(key: string, value: T) {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // Quota or a private-mode denial; geometry just won't persist.
  }
}

/** Clamp a value into [min, max]. */
function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), max);
}

/**
 * A sensible default floating-window position: inset from the top-right, large
 * enough to be useful but never off-screen.
 */
function defaultRect(): TCopilotWindowRect {
  const width = FLOATING_DEFAULT_WIDTH;
  const height = FLOATING_DEFAULT_HEIGHT;
  // Guard for SSR and tiny viewports.
  const vw = typeof window !== "undefined" ? window.innerWidth : 1440;
  const vh = typeof window !== "undefined" ? window.innerHeight : 900;
  const x = clamp(vw - width - 24, 16, Math.max(16, vw - width));
  const y = clamp(vh - height - 24, 16, Math.max(16, vh - height));
  return {
    x,
    y,
    width: clamp(width, FLOATING_MIN_WIDTH, vw - 32),
    height: clamp(height, FLOATING_MIN_HEIGHT, vh - 32),
  };
}

/**
 * Keep a floating rectangle inside the current viewport, including after a
 * resize. Called on every move/resize and on ``window.resize``.
 */
export function constrainRect(rect: TCopilotWindowRect, viewport = { width: 0, height: 0 }): TCopilotWindowRect {
  const vw = viewport.width || (typeof window !== "undefined" ? window.innerWidth : 1440);
  const vh = viewport.height || (typeof window !== "undefined" ? window.innerHeight : 900);
  const width = clamp(rect.width, FLOATING_MIN_WIDTH, Math.max(FLOATING_MIN_WIDTH, vw - 16));
  const height = clamp(rect.height, FLOATING_MIN_HEIGHT, Math.max(FLOATING_MIN_HEIGHT, vh - 16));
  const maxX = Math.max(0, vw - width);
  const maxY = Math.max(0, vh - height);
  return { x: clamp(rect.x, 0, maxX), y: clamp(rect.y, 0, maxY), width, height };
}

/**
 * The floating window's persisted rectangle, kept inside the viewport.
 * Returns the rect plus setters; writes are debounced to localStorage.
 */
export function useFloatingWindowGeometry() {
  const [rect, setRect] = useState<TCopilotWindowRect>(() => constrainRect(readGeometry(FLOATING_KEY, defaultRect())));
  const writeTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  // Re-constrain when the browser is resized so the window never leaves the viewport.
  useEffect(() => {
    if (typeof window === "undefined") return;
    const onResize = () => setRect((previous) => constrainRect(previous));
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  const commit = useCallback((next: TCopilotWindowRect) => {
    const constrained = constrainRect(next);
    setRect(constrained);
    if (writeTimer.current) clearTimeout(writeTimer.current);
    writeTimer.current = setTimeout(() => writeGeometry(FLOATING_KEY, constrained), 250);
  }, []);

  return useMemo(() => ({ rect, setRect: commit }), [rect, commit]);
}

/**
 * The launcher's persisted anchor. Returns the point plus a setter; the point is
 * a (x, y) the launcher is centered on. Nudged away from primary buttons before
 * it is written.
 */
export function useLauncherGeometry() {
  const [point, setPoint] = useState<TCopilotLauncherPoint>(() => readGeometry(LAUNCHER_KEY, { x: 0, y: 0 }));

  const commit = useCallback((next: TCopilotLauncherPoint) => {
    setPoint(next);
    writeGeometry(LAUNCHER_KEY, next);
  }, []);

  return useMemo(() => ({ point, setPoint: commit }), [point, commit]);
}

/**
 * Nudge a launcher point away from any page element that matches the primary-
 * button selectors (so the launcher never sits on top of the page's own
 * primary buttons). Returns the adjusted point.
 */
export function nudgeAwayFromPrimaryButtons(
  point: TCopilotLauncherPoint,
  radius = LAUNCHER_NUDGE_RADIUS
): TCopilotLauncherPoint {
  if (typeof window === "undefined") return point;
  const center = { x: point.x, y: point.y };
  const candidates = Array.from(
    document.querySelectorAll<HTMLElement>(
      'button[data-primary], button[data-variant="primary"], .propel-primary, [data-testid="primary-action"]'
    )
  );
  for (const el of candidates) {
    const rect = el.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) continue;
    const cx = rect.left + rect.width / 2;
    const cy = rect.top + rect.height / 2;
    const dx = center.x - cx;
    const dy = center.y - cy;
    const dist = Math.hypot(dx, dy);
    if (dist < radius && dist > 0) {
      const push = (radius - dist) / dist;
      center.x = cx + dx * (1 + push);
      center.y = cy + dy * (1 + push);
    }
  }
  // Keep the nudged point on screen.
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  return {
    x: clamp(center.x, 32, vw - 32),
    y: clamp(center.y, 32, vh - 32),
  };
}

/**
 * Move a launcher point clear of any open side panel that docks on the right
 * (the comment panel), so the launcher never covers its bottom-right controls
 * (the comment composer's Send button). Returns the adjusted point.
 */
export function nudgeAwayFromSidePanels(point: TCopilotLauncherPoint): TCopilotLauncherPoint {
  if (typeof window === "undefined") return point;
  let x = point.x;
  // Measure the launcher's real half-width (the pill carries the label and a
  // badge, so it is wider than the old 40px assumption). Fall back to 40px.
  const launcherEl = document.querySelector<HTMLElement>('[data-testid="copilot-launcher"]');
  const launcherHalf = launcherEl ? launcherEl.getBoundingClientRect().width / 2 : 40;
  for (const el of document.querySelectorAll<HTMLElement>('aside[data-variant="docked"]')) {
    const rect = el.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) continue;
    if (x + launcherHalf > rect.left) x = rect.left - launcherHalf;
  }
  const vw = window.innerWidth;
  return { ...point, x: clamp(x, 32, vw - 32) };
}
