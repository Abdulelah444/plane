/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
import { useCallback, useEffect, useRef, useState } from "react";
// plane imports
import { AiStar1Outline } from "@makeplane/propel/icons";
import { cn } from "@plane/utils";
// hooks
import { useCopilot } from "@/hooks/store/use-copilot";
// local
import { nudgeAwayFromPrimaryButtons, useLauncherGeometry, type TCopilotLauncherPoint } from "./window-geometry";

type Props = {
  /** Opens the panel; called only on a click (never after a drag). */
  onOpen: () => void;
  /** Captures any selected text before the panel opens. */
  onCaptureTextSelection: () => void;
};

/**
 * The floating Copilot launcher: a draggable FAB that snaps to the nearest
 * edge, remembers its position, nudges away from the page's primary buttons,
 * and never opens on a drag. While the Copilot is working it shows an activity
 * dot, and when a turn finished (or an approval is waiting) it shows a badge.
 *
 * Hidden while the panel is open (except on a phone, where the panel covers it).
 */
export const CopilotLauncher = observer(function CopilotLauncher(props: Props) {
  const { onOpen, onCaptureTextSelection } = props;
  const { isOpen, isStreaming, isApplyingDecision, needsAttention } = useCopilot();
  const { point, setPoint } = useLauncherGeometry();

  // Where the launcher is actually drawn. A stored point of (0,0) on first run
  // means "unset", which snaps to the bottom-right on mount.
  const [drawn, setDrawn] = useState<TCopilotLauncherPoint | null>(() =>
    point.x === 0 && point.y === 0 ? null : point
  );

  // On first mount with no stored position, place at the default bottom-right.
  const rootRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (drawn) return;
    if (typeof window === "undefined") return;
    setDrawn({ x: window.innerWidth - 40, y: window.innerHeight - 40 });
  }, [drawn]);

  const dragState = useRef<{
    pointerId: number;
    startX: number;
    startY: number;
    origin: TCopilotLauncherPoint;
    moved: boolean;
  } | null>(null);

  // Snap a point to the nearest edge and persist it.
  const settle = useCallback(
    (next: TCopilotLauncherPoint) => {
      if (typeof window === "undefined") return;
      const vw = window.innerWidth;
      const half = 40; // roughly half the button's width plus padding
      const snapped = {
        x: next.x < vw / 2 ? half : vw - half,
        y: next.y,
      };
      const nudged = nudgeAwayFromPrimaryButtons(snapped);
      setDrawn(nudged);
      setPoint(nudged);
    },
    [setPoint]
  );

  const handlePointerDown = (e: React.PointerEvent) => {
    onCaptureTextSelection();
    dragState.current = {
      pointerId: e.pointerId,
      startX: e.clientX,
      startY: e.clientY,
      origin: drawn ?? { x: 0, y: 0 },
      moved: false,
    };
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
  };

  const handlePointerMove = (e: React.PointerEvent) => {
    const state = dragState.current;
    if (!state || state.pointerId !== e.pointerId) return;
    const dx = e.clientX - state.startX;
    const dy = e.clientY - state.startY;
    if (Math.abs(dx) < 4 && Math.abs(dy) < 4) return;
    state.moved = true;
    setDrawn({ x: state.origin.x + dx, y: state.origin.y + dy });
  };

  const handlePointerUp = (e: React.PointerEvent) => {
    const state = dragState.current;
    if (!state || state.pointerId !== e.pointerId) return;
    dragState.current = null;
    if (state.moved) {
      const dx = e.clientX - state.startX;
      const dy = e.clientY - state.startY;
      settle({ x: state.origin.x + dx, y: state.origin.y + dy });
    } else {
      onOpen();
    }
  };

  // Keep it on-screen if the browser is resized or rotated, and clear of the
  // vault preview panel when one is open (the vault sets --vault-preview-width
  // on :root while its preview is shown).
  useEffect(() => {
    if (typeof window === "undefined") return;
    const constrain = () =>
      setDrawn((previous) => {
        if (!previous) return previous;
        const vw = window.innerWidth;
        const vh = window.innerHeight;
        const previewWidth = Number.parseFloat(
          getComputedStyle(document.documentElement).getPropertyValue("--vault-preview-width") || "0"
        );
        // The preview sits on the right; keep the launcher left of it.
        const maxX = Number.isFinite(previewWidth) && previewWidth > 0 ? vw - previewWidth - 24 : vw - 20;
        return {
          x: Math.min(Math.max(previous.x, 20), Math.max(20, maxX)),
          y: Math.min(Math.max(previous.y, 20), vh - 20),
        };
      });
    window.addEventListener("resize", constrain);
    return () => window.removeEventListener("resize", constrain);
  }, []);

  // The launcher stays mounted (it fades to opacity-0 while the panel is open)
  // so its position persists and it fades back in on close.
  const working = isStreaming || isApplyingDecision;

  return (
    <button
      ref={rootRef}
      type="button"
      aria-label="Open copilot"
      data-testid="copilot-launcher"
      onPointerDown={handlePointerDown}
      onPointerMove={handlePointerMove}
      onPointerUp={handlePointerUp}
      onPointerCancel={() => (dragState.current = null)}
      className={cn(
        "copilot-launcher shadow-lg fixed z-40 flex items-center gap-2 rounded-full border border-subtle bg-layer-1 px-4 py-2 text-body-sm-medium text-primary transition-opacity duration-200 hover:bg-layer-2",
        isOpen ? "pointer-events-none opacity-0" : "opacity-100",
        "touch-none select-none"
      )}
      style={drawn ? { transform: `translate(-50%, -50%)`, left: drawn.x, top: drawn.y } : { right: 24, bottom: 24 }}
    >
      <span className="relative">
        <AiStar1Outline className="size-4" />
        {working && (
          <span
            aria-hidden
            data-testid="copilot-launcher-activity"
            className="ring-layer-1 absolute -top-0.5 -right-0.5 size-2 animate-pulse rounded-full bg-accent-primary ring-2"
          />
        )}
      </span>
      Copilot
      {needsAttention && !working && (
        <span
          aria-hidden
          data-testid="copilot-launcher-badge"
          className="grid size-4 place-items-center rounded-full bg-danger-primary text-caption-xs-regular text-white"
        >
          1
        </span>
      )}
    </button>
  );
});
