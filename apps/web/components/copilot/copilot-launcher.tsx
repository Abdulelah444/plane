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
import { useUser } from "@/hooks/store/user";
// local
import { useCopilotInlineEnabled } from "./use-copilot-inline";
import {
  constrainLauncherPoint,
  nudgeAwayFromPrimaryButtons,
  nudgeAwayFromSidePanels,
  useLauncherGeometry,
  type TCopilotLauncherPoint,
} from "./window-geometry";
import { SparkMascot } from "./spark-mascot/spark-mascot";
import { useMascotConfig } from "./spark-mascot/mascot-settings.store";
import type { MascotState } from "./spark-mascot/spark-engine";
import { aiQuip, pickCanned } from "./spark-mascot/mascot-quips";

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
 * The floating Copilot launcher: an orb fixed to the window, portalled into <body>
 * (no layout ancestor can clip or reposition it, and it adds nothing to the page's
 * height), dragged anywhere on screen and remembered per person. It never opens on
 * a drag. While the Copilot is working it shows an activity dot, and when a turn
 * finished (or an approval is waiting) it shows a badge.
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
  const size = mascotConfig.size ?? 80;
  const { data: currentUser } = useUser();
  // When the panel is docked, the orb sits beside it (left of a right-docked panel) instead of hiding.
  const besidePanel = isOpen && dockSide === "right" && mode !== "floating";
  const { point, setPoint } = useLauncherGeometry(currentUser?.id ?? "anonymous", size);

  // Agent suggestions arrive while the panel is closed, so the badge asks the
  // server for the open count when the page loads (and again per workspace).
  useEffect(() => {
    if (workspaceSlug) void loadSuggestionCount(workspaceSlug);
  }, [workspaceSlug, loadSuggestionCount]);

  // The person's own spot (saved, or the default once the window size is known) and
  // the spot actually drawn: `base` nudged clear of any open side panel, so closing
  // the panel returns the orb to `base`. Both start null on the server and on the
  // client's first render, so hydration matches.
  const [base, setBase] = useState<TCopilotLauncherPoint | null>(null);
  const [drawn, setDrawn] = useState<TCopilotLauncherPoint | null>(null);

  useEffect(() => {
    if (point) setBase((previous) => previous ?? point);
  }, [point]);

  // A portal into <body> only exists on the client; render the same markup inline
  // until mounted so the server HTML and the first client render match.
  const [isMounted, setIsMounted] = useState(false);
  useEffect(() => setIsMounted(true), []);

  const applyNudge = useCallback(() => {
    setDrawn((previous) => {
      const current = previous ?? base;
      return current ? nudgeAwayFromSidePanels(constrainLauncherPoint(current, size), size) : null;
    });
  }, [base, size]);

  // Move clear of an open side panel (the comment panel emits the event) and keep
  // the orb inside the window when the window is resized.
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
  // True while the launcher is being dragged — drives the orb's comet wake.
  const [isDragging, setIsDragging] = useState(false);

  // Quips: one short line the orb says when something happens. Reactions always
  // get a word; quieter states only now and then — and never more than once
  // per 20 s, so it stays charming rather than chatty.
  const [quip, setQuip] = useState<{ text: string; key: number } | null>(null);
  const mascotConfigRef = useRef(mascotConfig);
  mascotConfigRef.current = mascotConfig;
  const quipRef = useRef({ lastAt: 0, lastText: "", cache: new Map<string, string[]>() });
  const quipTimer = useRef(0);
  useEffect(() => () => window.clearTimeout(quipTimer.current), []);
  const showQuip = useCallback((text: string) => {
    setQuip({ text, key: Date.now() });
    window.clearTimeout(quipTimer.current);
    quipTimer.current = window.setTimeout(() => setQuip(null), 4500);
  }, []);
  const handleStateChange = useCallback(
    (s: MascotState) => {
      const cfg = mascotConfigRef.current;
      if (cfg.quips === "off" || document.hidden) return;
      const q = quipRef.current;
      const now = Date.now();
      const isReaction = s === "success" || s === "error" || s === "attention";
      if (!isReaction && (s === "idle" ? now - q.lastAt < 90_000 : Math.random() > 0.25)) return;
      if (now - q.lastAt < (isReaction ? 20_000 : 60_000)) return;
      q.lastAt = now;
      const say = (text: string) => {
        q.lastText = text;
        showQuip(text);
      };
      const canned = () => say(pickCanned(s, q.lastText));
      if (cfg.quips !== "ai" || !cfg.quipEndpoint.trim()) {
        canned();
        return;
      }
      const key = s;
      const known = q.cache.get(key) ?? [];
      if (known.length >= 4 && Math.random() < 0.6) {
        say(known[Math.floor(Math.random() * known.length)]);
        return;
      }
      void aiQuip(s, cfg).then((text) => {
        if (!text) {
          canned();
          return;
        }
        q.cache.set(key, [...known, text].slice(-8));
        say(text);
      });
    },
    [showQuip]
  );

  // Springy snap-to-edge: the launcher glides to its new edge with a slight
  // overshoot instead of teleporting. Reduced motion settles instantly.
  const drawnRef = useRef<TCopilotLauncherPoint | null>(null);
  drawnRef.current = drawn;
  const springRaf = useRef(0);
  useEffect(() => () => cancelAnimationFrame(springRaf.current), []);
  const springTo = useCallback(
    (target: TCopilotLauncherPoint) => {
      cancelAnimationFrame(springRaf.current);
      const from = drawnRef.current;
      if (!from || mascotConfig.reducedMotion || typeof window === "undefined") {
        setDrawn(target);
        return;
      }
      let x = from.x;
      let y = from.y;
      let vx = 0;
      let vy = 0;
      let last = performance.now();
      const stiffness = 170;
      const damping = 22;
      const step = (now: number) => {
        const dt = Math.min(0.05, (now - last) / 1000);
        last = now;
        vx += (-stiffness * (x - target.x) - damping * vx) * dt;
        vy += (-stiffness * (y - target.y) - damping * vy) * dt;
        x += vx * dt;
        y += vy * dt;
        if (Math.abs(x - target.x) < 0.5 && Math.abs(y - target.y) < 0.5 && Math.abs(vx) < 10 && Math.abs(vy) < 10) {
          setDrawn(target);
          return;
        }
        setDrawn({ x, y });
        springRaf.current = requestAnimationFrame(step);
      };
      springRaf.current = requestAnimationFrame(step);
    },
    [mascotConfig.reducedMotion]
  );

  // Persist the spot the orb was dropped at, nudged clear of the page's primary buttons.
  const settle = useCallback(
    (next: TCopilotLauncherPoint) => {
      const nudged = nudgeAwayFromPrimaryButtons(next, size);
      setBase(nudged);
      setPoint(nudged);
      springTo(nudged);
    },
    [setPoint, springTo, size]
  );

  const handlePointerDown = (e: React.PointerEvent) => {
    onCaptureTextSelection();
    cancelAnimationFrame(springRaf.current);
    justDraggedRef.current = false;
    dragState.current = {
      pointerId: e.pointerId,
      startX: e.clientX,
      startY: e.clientY,
      origin: drawn ?? base ?? { x: 0, y: 0 },
      moved: false,
    };
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
  };

  const handlePointerMove = (e: React.PointerEvent) => {
    const state = dragState.current;
    if (!state || state.pointerId !== e.pointerId) return;
    const dx = e.clientX - state.startX;
    const dy = e.clientY - state.startY;
    if (!state.moved && Math.abs(dx) < 4 && Math.abs(dy) < 4) return;
    state.moved = true;
    setIsDragging(true);
    // Clamped while dragging: the orb can never be dragged off screen.
    setDrawn(constrainLauncherPoint({ x: state.origin.x + dx, y: state.origin.y + dy }, size));
  };

  const handlePointerUp = (e: React.PointerEvent) => {
    const state = dragState.current;
    if (!state || state.pointerId !== e.pointerId) return;
    dragState.current = null;
    setIsDragging(false);
    if (state.moved) {
      justDraggedRef.current = true;
      settle(drawn ?? state.origin);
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

  // The launcher is itself an inline entry point: a person who switched those
  // off still reaches the copilot through Power-K (and the panel's own window
  // state), so the floating button disappears rather than nagging them.
  if (!enabled) return null;

  // The launcher stays mounted (it fades to opacity-0 while the panel is open)
  // so its position persists and it fades back in on close.
  const working = isStreaming || isApplyingDecision;
  // A bubble on the right half of the screen grows leftward so it never leaves the viewport.
  const quipGrowsLeft = typeof window === "undefined" ? true : (drawn?.x ?? window.innerWidth) > window.innerWidth / 2;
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

  const spot = drawn ?? base;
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
      onPointerCancel={() => {
        dragState.current = null;
        setIsDragging(false);
      }}
      onClick={handleClick}
      className={cn(
        // `fixed` + a portal into <body>: anchored to the viewport, never to the
        // page flow (a `relative` orb in <body> made the document one screen taller).
        // z-[55] is the app's floating layer: above the page and panels, below dialogs.
        "copilot-launcher fixed z-[55] grid place-items-center rounded-full transition-opacity duration-200",
        // Faded out while the panel is open, never unmounted: the panel shows
        // in-flight turns in the DOM and a hidden launcher must not leave a
        // stray focus target behind.
        isOpen && !besidePanel ? "pointer-events-none opacity-0" : "opacity-100",
        "touch-none select-none"
      )}
      style={{
        width: size,
        height: size,
        ...(besidePanel
          ? { right: dockedWidth + 24, bottom: 24 }
          : spot
            ? { left: spot.x, top: spot.y }
            : { right: 24, bottom: 24 }),
      }}
    >
      <SparkMascot
        config={mascotConfig}
        className="size-full"
        interactive
        dragPosition={isDragging ? drawn : null}
        onStateChange={handleStateChange}
      />
      {quip && (
        <span
          key={quip.key}
          aria-hidden
          data-testid="copilot-launcher-quip"
          className={cn(
            "pointer-events-none absolute bottom-full z-50 mb-2 max-w-[14rem] rounded-lg border border-subtle bg-layer-1 px-2 py-1 text-left text-caption-xs-regular whitespace-normal text-secondary",
            // grow away from the nearest screen edge
            quipGrowsLeft ? "right-0" : "left-0"
          )}
        >
          {quip.text}
        </span>
      )}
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
