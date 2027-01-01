/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useState, type RefObject } from "react";

/** One icon action of the Copilot header. `badge` is drawn over the icon. */
export type THeaderAction = {
  key: string;
  label: string;
  onClick: (event: React.MouseEvent) => void;
  icon: React.ReactNode;
  disabled?: boolean;
  active?: boolean;
  badge?: React.ReactNode;
  testId?: string;
};

/** One header icon with its gap (`size-6` + `gap-1`): the width a fold frees or costs. */
export const HEADER_ICON_STEP = 28;

/**
 * How many of `keys` (given in fold order: the first folds first) must move into
 * the "more" menu so the header's one row fits. The browser's layout is the oracle:
 * `freeSpace` is how much room the row has left (negative when it overflows), and
 * the count changes by one icon at a time, so each step is one re-render and the
 * row settles before the user sees it. An icon is only put back when a whole
 * icon's width is free, which is what stops fold/unfold from oscillating at the
 * boundary. Bounded by the number of icons, so it always settles.
 */
export function nextFoldCount(current: number, freeSpace: number, total: number): number {
  if (freeSpace < 0 && current < total) return current + 1;
  if (freeSpace >= HEADER_ICON_STEP && current > 0) return current - 1;
  return current;
}

/**
 * The fold state for the Copilot header: the first `folded` of `keys` sit in the
 * "more" menu. The header is re-measured after every commit and whenever its own
 * box changes (the panel is resized, the mode switches and swaps icons), so the
 * row is never left overflowing between renders.
 */
export function useHeaderFold(headerRef: RefObject<HTMLElement | null>, keys: string[]): string[] {
  const [folded, setFolded] = useState(0);
  useEffect(() => {
    const header = headerRef.current;
    if (!header) return;
    const measure = () => {
      const free = header.clientWidth - header.scrollWidth;
      setFolded((current) => nextFoldCount(current, free, keys.length));
    };
    // After the commit (the DOM is final), and again on the next frame, once the
    // browser has laid out anything swapped in by this render (icons, badges).
    measure();
    const frame = requestAnimationFrame(measure);
    const observer = new ResizeObserver(measure);
    observer.observe(header);
    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
    };
  });
  return keys.slice(0, folded);
}
