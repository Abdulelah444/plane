/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 *
 * <SparkMascot /> — the copilot's particle presence.
 *
 * By default it derives its state and intensity from the copilot store
 * (use it inside the copilot panel). Pass `state` / `intensity` to drive it
 * manually (settings previews, storybook, tests).
 */

import { useEffect, useRef, useContext } from "react";
// store
import { StoreContext } from "@/lib/store-context";
// spark
import { SparkEngine } from "./spark-engine";
import type { MascotState } from "./spark-engine";
import { DEFAULT_MASCOT_CONFIG } from "./mascot.config";
import type { MascotConfig } from "./mascot.config";
import { createSignals, deriveMascotState, deriveIntensity } from "./mascot-state";

export interface SparkMascotProps {
  /** Override the store-derived state (for previews). */
  state?: MascotState;
  /** Override the store-derived intensity, 0..1. */
  intensity?: number;
  config?: MascotConfig;
  className?: string;
  /** Pointer lean + press kick (wire it on the launcher, not on static previews). */
  interactive?: boolean;
  /** Current centre while the launcher is being dragged, else null — drives the wake. */
  dragPosition?: { x: number; y: number } | null;
  /** Called whenever the derived state changes (the host shows a quip). */
  onStateChange?: (state: MascotState) => void;
}

export function SparkMascot(props: SparkMascotProps) {
  const {
    state,
    intensity,
    config = DEFAULT_MASCOT_CONFIG,
    className,
    interactive = false,
    dragPosition = null,
    onStateChange,
  } = props;

  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const store = useContext(StoreContext);

  const stateRef = useRef<MascotState | undefined>(state);
  const intensityRef = useRef<number | undefined>(intensity);
  const configRef = useRef<MascotConfig>(config);
  const storeRef = useRef(store);
  const dragRef = useRef<{ x: number; y: number } | null>(dragPosition);
  const onStateChangeRef = useRef(onStateChange);
  stateRef.current = state;
  intensityRef.current = intensity;
  configRef.current = config;
  storeRef.current = store;
  dragRef.current = dragPosition;
  onStateChangeRef.current = onStateChange;

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return undefined;
    const ctx = canvas.getContext("2d");
    if (!ctx) return undefined;

    const engine = new SparkEngine(configRef.current);
    const signals = createSignals();
    let raf = 0;
    let w = 1;
    let h = 1;
    // Interaction: the canvas leans toward the pointer and kicks on press.
    // Static previews skip this (interactive=false).
    const onMove = (e: PointerEvent) => {
      const rect = canvas.getBoundingClientRect();
      engine.setPointer(e.clientX - rect.left, e.clientY - rect.top);
    };
    const onLeave = () => engine.setPointer(null, null);
    const onDown = () => engine.press();
    if (interactive) {
      canvas.addEventListener("pointermove", onMove);
      canvas.addEventListener("pointerleave", onLeave);
      canvas.addEventListener("pointerdown", onDown);
    }
    let lastDrag: { x: number; y: number; t: number } | null = null;
    let lastReported: MascotState | null = null;

    const resize = () => {
      const rect = canvas.getBoundingClientRect();
      w = Math.max(1, Math.round(rect.width || canvas.offsetWidth || 1));
      h = Math.max(1, Math.round(rect.height || canvas.offsetHeight || 1));
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    };
    resize();

    let last = performance.now();
    const loop = (now: number) => {
      const dt = Math.min(0.05, Math.max(0, (now - last) / 1000));
      last = now;
      engine.setConfig(configRef.current);

      const s = stateRef.current ?? deriveMascotState(storeRef.current?.copilot, signals, now);
      const i =
        intensityRef.current ??
        (stateRef.current ? 0 : deriveIntensity(storeRef.current?.copilot, signals, now, configRef.current));

      // drag wake: velocity from the launcher's own motion, px/s
      const dp = dragRef.current;
      if (dp && lastDrag && now > lastDrag.t)
        engine.setMotion(
          ((dp.x - lastDrag.x) * 1000) / (now - lastDrag.t),
          ((dp.y - lastDrag.y) * 1000) / (now - lastDrag.t)
        );
      else engine.setMotion(0, 0);
      lastDrag = dp ? { x: dp.x, y: dp.y, t: now } : null;

      if (s !== lastReported) {
        lastReported = s;
        onStateChangeRef.current?.(s);
      }
      engine.update(dt, s, i);
      engine.draw(ctx, w, h);
      raf = requestAnimationFrame(loop);
    };
    raf = requestAnimationFrame(loop);

    const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(resize) : null;
    ro?.observe(canvas);

    return () => {
      cancelAnimationFrame(raf);
      ro?.disconnect();
      canvas.removeEventListener("pointermove", onMove);
      canvas.removeEventListener("pointerleave", onLeave);
      canvas.removeEventListener("pointerdown", onDown);
    };
  }, []);

  return <canvas ref={canvasRef} className={className} aria-hidden="true" />;
}
