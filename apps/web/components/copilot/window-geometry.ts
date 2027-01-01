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

/** One launcher anchor (the launcher's top-left corner in viewport px). */
export type TCopilotLauncherPoint = {
  x: number;
  y: number;
};

/** The launcher is nudged away from these page primary buttons so it never covers them. */
export const LAUNCHER_NUDGE_RADIUS = 64;

/** The launcher's default spot: this far from the window's bottom-right corner. */
export const LAUNCHER_MARGIN = 24;

/**
 * Minimums and defaults for the floating window, in px. The header's controls (title,
 * model name, the three always-visible icons) need 380px to stay on one row.
 */
export const FLOATING_MIN_WIDTH = 380;
export const FLOATING_MIN_HEIGHT = 320;
export const FLOATING_DEFAULT_WIDTH = 480;
export const FLOATING_DEFAULT_HEIGHT = 560;

const FLOATING_KEY = "plane:copilot:window-geometry";
/** The launcher's spot is saved per person, so two accounts on one browser keep their own. */
const LAUNCHER_KEY = (userId: string) => `plane:copilot:launcher-geometry:${userId}`;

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
 * Where the launcher sits by default: its top-left corner, a LAUNCHER_MARGIN inset
 * from the window's bottom-right corner. `null` when the browser window is not known yet.
 */
export function defaultLauncherPoint(size: number, viewport = { width: 0, height: 0 }): TCopilotLauncherPoint | null {
  const vw = viewport.width || (typeof window !== "undefined" ? window.innerWidth : 0);
  const vh = viewport.height || (typeof window !== "undefined" ? window.innerHeight : 0);
  if (!vw || !vh) return null;
  return { x: vw - size - LAUNCHER_MARGIN, y: vh - size - LAUNCHER_MARGIN };
}

/**
 * Keep a launcher rectangle (its top-left corner plus its size) wholly inside the
 * window. Used while dragging, on window resize, and on load for a spot that was
 * saved on a different window size — the launcher can never be left off screen.
 */
export function constrainLauncherPoint(
  point: TCopilotLauncherPoint,
  size: number,
  viewport = { width: 0, height: 0 }
): TCopilotLauncherPoint {
  const vw = viewport.width || (typeof window !== "undefined" ? window.innerWidth : 0);
  const vh = viewport.height || (typeof window !== "undefined" ? window.innerHeight : 0);
  return {
    x: clamp(point.x, 0, Math.max(0, vw - size)),
    y: clamp(point.y, 0, Math.max(0, vh - size)),
  };
}

/**
 * The launcher's persisted spot (its top-left corner), kept per person in
 * localStorage. `point` is null until the person has dragged it somewhere (or the
 * window size is known, for the default); the first render on both the server and
 * the client reads nothing, so hydration matches.
 */
export function useLauncherGeometry(userId: string, size: number) {
  const [point, setPoint] = useState<TCopilotLauncherPoint | null>(null);
  // Read the saved spot after mount only (reading it while rendering would break hydration).
  useEffect(() => {
    const stored = readGeometry<TCopilotLauncherPoint>(LAUNCHER_KEY(userId), { x: 0, y: 0 });
    setPoint(constrainLauncherPoint(stored.x || stored.y ? stored : (defaultLauncherPoint(size) ?? stored), size));
  }, [userId, size]);
  // A saved spot from a bigger window is pulled back inside whenever the window changes.
  useEffect(() => {
    const onResize = () => setPoint((previous) => (previous ? constrainLauncherPoint(previous, size) : previous));
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, [size]);

  const commit = useCallback(
    (next: TCopilotLauncherPoint) => {
      const constrained = constrainLauncherPoint(next, size);
      setPoint(constrained);
      writeGeometry(LAUNCHER_KEY(userId), constrained);
    },
    [userId, size]
  );

  return useMemo(() => ({ point, setPoint: commit }), [point, commit]);
}

/**
 * Nudge a launcher spot (its top-left corner) away from any page element that
 * matches the primary-button selectors, so the orb never sits on top of the
 * page's own primary buttons. Returns the adjusted spot, inside the window.
 */
export function nudgeAwayFromPrimaryButtons(
  point: TCopilotLauncherPoint,
  size: number,
  radius = LAUNCHER_NUDGE_RADIUS
): TCopilotLauncherPoint {
  if (typeof window === "undefined") return point;
  const center = { x: point.x + size / 2, y: point.y + size / 2 };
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
  return constrainLauncherPoint({ x: center.x - size / 2, y: center.y - size / 2 }, size);
}

/**
 * Move a launcher spot (its top-left corner) clear of any open side panel that
 * docks on the right (the comment panel), so the orb never covers its
 * bottom-right controls (the comment composer's Send button). Returns the
 * adjusted spot, inside the window.
 */
export function nudgeAwayFromSidePanels(point: TCopilotLauncherPoint, size: number): TCopilotLauncherPoint {
  if (typeof window === "undefined") return point;
  let x = point.x;
  // Measure the orb's real width (the person may have resized it). Fall back to `size`.
  const launcherEl = document.querySelector<HTMLElement>('[data-testid="copilot-launcher"]');
  const width = launcherEl ? launcherEl.getBoundingClientRect().width : size;
  for (const el of document.querySelectorAll<HTMLElement>('aside[data-variant="docked"]')) {
    const rect = el.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) continue;
    if (x + width > rect.left) x = rect.left - width;
  }
  return constrainLauncherPoint({ ...point, x }, size);
}
