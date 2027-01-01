/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
// plane imports
import { useTranslation } from "@plane/i18n";
import { cn } from "@plane/utils";
// hooks
import { useCopilot } from "@/hooks/store/use-copilot";
// local
import { useCopilotInlineEnabled } from "./use-copilot-inline";
import {
  nudgeAwayFromPrimaryButtons,
  nudgeAwayFromSidePanels,
  useLauncherGeometry,
  type TCopilotLauncherPoint,
} from "./window-geometry";
import { SparkMascot } from "./spark-mascot/spark-mascot";
import { useMascotConfig } from "./spark-mascot/mascot-settings.store";

type Props = {
  /** Opens the panel; called only on a click (never after a drag). */
  onOpen: () => void;
  /** The workspace whose agent suggestions the badge counts (optional). */
  workspaceSlug?: string;
  /** Captures any selected text before the panel opens. */
  onCaptureTextSelection: () => void;
  /** The panel focuses this button when it closes, so keyboard focus returns to the launcher. */
  launcherRef?: React.RefObject<HTMLButtonElement | null>;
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
  const { onOpen, onCaptureTextSelection, launcherRef, workspaceSlug } = props;
  const { t } = useTranslation();
  const {
    isOpen,
    isStreaming,
    isApplyingDecision,
    needsAttention,
    pendingSuggestionCount,
    loadSuggestionCount,
    mode,
    dockSide,
    dockedWidth,
  } = useCopilot();
  const enabled = useCopilotInlineEnabled();
  const mascotConfig = useMascotConfig();
  // When the panel is docked, the orb sits beside it (left of a right-docked panel) instead of hiding.
  const besidePanel = isOpen && dockSide === "right" && mode !== "floating";
  const { point, setPoint } = useLauncherGeometry();

  // Agent suggestions arrive while the panel is closed, so the badge asks the
  // server for the open count when the page loads (and again per workspace).
  useEffect(() => {
    if (workspaceSlug) void loadSuggestionCount(workspaceSlug);
  }, [workspaceSlug, loadSuggestionCount]);

  // Where the launcher is actually drawn. A stored point of (0,0) on first run
  // means "unset", which snaps to the bottom-right on mount. `base` is the
  // user's own position (un-nudged, persisted); `drawn` is `base` nudged clear
  // of any open side panel, so closing a panel returns the launcher to `base`.
  const [base, setBase] = useState<TCopilotLauncherPoint | null>(() => (point.x === 0 && point.y === 0 ? null : point));

  // The nudged position, recomputed from `base` whenever a side panel opens,
  // closes or resizes — never on ordinary DOM changes (keystrokes etc.).
  const [drawn, setDrawn] = useState<TCopilotLauncherPoint | null>(null);
  // Portalling to <body> frees the fixed launcher from any transformed or
  // shortened layout ancestor, but a portal only exists on the client — render
  // inline until mounted so hydration still matches the server.
  const [isMounted, setIsMounted] = useState(false);
  useEffect(() => setIsMounted(true), []);

  const applyNudge = useCallback(() => {
    setDrawn((previous) => {
      const current = previous ?? base;
      if (!current) return null;
      const vw = window.innerWidth;
      const vh = window.innerHeight;
      // Keep the whole orb on-screen: the margin is its half-size, so a
      // position persisted on a different window size (resized window, another
      // monitor, devtools open) can never strand the launcher below the fold.
      const margin = Math.max(20, (mascotConfig.size ?? 80) / 2 + 8);
      const constrained = {
        x: Math.min(Math.max(current.x, margin), Math.max(margin, vw - margin)),
        y: Math.min(Math.max(current.y, margin), Math.max(margin, vh - margin)),
      };
      return nudgeAwayFromSidePanels(constrained);
    });
  }, [base]);

  // On first mount with no stored position, place at the default bottom-right.
  useEffect(() => {
    if (base) return;
    if (typeof window === "undefined") return;
    const initial = { x: window.innerWidth - 40, y: window.innerHeight - 40 };
    setBase(initial);
    setDrawn(nudgeAwayFromSidePanels(initial));
  }, [base]);

  // React to a side panel opening, closing or resizing (the comment panel emits
  // this), and to the viewport resize — not to every DOM mutation.
  useEffect(() => {
    if (typeof window === "undefined") return;
    applyNudge();
    window.addEventListener("resize", applyNudge);
    window.addEventListener("plane:side-panel-change", applyNudge);
    return () => {
      window.removeEventListener("resize", applyNudge);
      window.removeEventListener("plane:side-panel-change", applyNudge);
    };
  }, [applyNudge]);

  const dragState = useRef<{
    pointerId: number;
    startX: number;
    startY: number;
    origin: TCopilotLauncherPoint;
    moved: boolean;
  } | null>(null);
  // True from the moment a drag ends until the browser fires its click, so that
  // click is recognised as "end of a drag" and never reopens the panel.
  const justDraggedRef = useRef(false);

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
      setBase(nudged);
      setPoint(nudged);
      setDrawn(nudged);
    },
    [setPoint]
  );

  const handlePointerDown = (e: React.PointerEvent) => {
    onCaptureTextSelection();
    justDraggedRef.current = false;
    dragState.current = {
      pointerId: e.pointerId,
      startX: e.clientX,
      startY: e.clientY,
      origin: base ?? { x: 0, y: 0 },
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
      justDraggedRef.current = true;
      const dx = e.clientX - state.startX;
      const dy = e.clientY - state.startY;
      settle({ x: state.origin.x + dx, y: state.origin.y + dy });
    }
    // A click without movement falls through to ``onClick``, which opens the
    // panel for both mouse and keyboard (Enter/Space) activation.
  };

  // Opens the panel on activation. The button is the drag handle too, so a click
  // that immediately follows a finished drag is suppressed — otherwise a drag
  // would reopen the panel the moment the pointer lifts.
  const handleClick = () => {
    if (justDraggedRef.current) {
      justDraggedRef.current = false;
      return;
    }
    onOpen();
  };

  // Keep it on-screen if the browser is resized or rotated, and move clear of a
  // docked side panel (the comment panel) whenever one opens or closes, so the
  // launcher never covers its bottom-right controls (the Send button).
  useEffect(() => {
    if (typeof window === "undefined") return;
    const reposition = () =>
      setDrawn((previous) => {
        if (!previous) return previous;
        const vw = window.innerWidth;
        const vh = window.innerHeight;
        const constrained = {
          x: Math.min(Math.max(previous.x, 20), vw - 20),
          y: Math.min(Math.max(previous.y, 20), vh - 20),
        };
        return nudgeAwayFromSidePanels(constrained);
      });
    const mutationObserver = new MutationObserver(reposition);
    mutationObserver.observe(document.body, {
      childList: true,
      subtree: true,
      attributes: true,
      attributeFilter: ["data-variant"],
    });
    window.addEventListener("resize", reposition);
    return () => {
      mutationObserver.disconnect();
      window.removeEventListener("resize", reposition);
    };
  }, []);

  // The launcher is itself an inline entry point: a person who switched those
  // off still reaches the copilot through Power-K (and the panel's own window
  // state), so the floating button disappears rather than nagging them.
  if (!enabled) return null;

  // The launcher stays mounted (it fades to opacity-0 while the panel is open)
  // so its position persists and it fades back in on close.
  const working = isStreaming || isApplyingDecision;
  // The badge counts agent suggestions when there are any, otherwise it is the
  // chat's single "approval waiting" attention dot. A screen reader always gets
  // the fuller label.
  const badgeCount = pendingSuggestionCount > 0 ? pendingSuggestionCount : needsAttention ? 1 : 0;
  const attentionLabel =
    badgeCount === 0 || working
      ? null
      : pendingSuggestionCount > 0
        ? t("copilot.launcher.suggestions_waiting", { count: pendingSuggestionCount })
        : t("copilot.launcher.one_approval_waiting");

  const launcher = (
    <button
      ref={launcherRef}
      type="button"
      aria-label={
        attentionLabel
          ? t("copilot.launcher.open_with_attention", { label: attentionLabel })
          : t("copilot.launcher.open")
      }
      data-testid="copilot-launcher"
      onPointerDown={handlePointerDown}
      onPointerMove={handlePointerMove}
      onPointerUp={handlePointerUp}
      onPointerCancel={() => (dragState.current = null)}
      onClick={handleClick}
      className={cn(
        "copilot-launcher fixed relative z-40 grid place-items-center rounded-full transition-opacity duration-200",
        // Faded out while the panel is open, never unmounted: the panel shows
        // in-flight turns in the DOM and a hidden launcher must not leave a
        // stray focus target behind.
        isOpen && !besidePanel ? "pointer-events-none opacity-0" : "opacity-100",
        "touch-none select-none"
      )}
      style={{
        width: mascotConfig.size,
        height: mascotConfig.size,
        ...(besidePanel
          ? { right: dockedWidth + 24, bottom: 24 }
          : drawn
            ? { transform: "translate(-50%, -50%)", left: drawn.x, top: drawn.y }
            : { right: 24, bottom: 24 }),
      }}
    >
      <SparkMascot config={mascotConfig} className="size-full" />
      {working && (
        <span
          aria-hidden
          data-testid="copilot-launcher-activity"
          className="ring-layer-1 absolute -top-0.5 -right-0.5 size-2 animate-pulse rounded-full bg-accent-primary ring-2"
        />
      )}
      {badgeCount > 0 && !working && (
        <span
          aria-hidden
          data-testid="copilot-launcher-badge"
          className="grid min-w-4 place-items-center rounded-full bg-danger-primary px-1 text-caption-xs-regular text-white"
        >
          {badgeCount}
        </span>
      )}
    </button>
  );
  return isMounted && typeof document !== "undefined" ? createPortal(launcher, document.body) : launcher;
});
