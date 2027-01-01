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
}

export function SparkMascot(props: SparkMascotProps) {
  const { state, intensity, config = DEFAULT_MASCOT_CONFIG, className } = props;

  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const store = useContext(StoreContext);

  const stateRef = useRef<MascotState | undefined>(state);
  const intensityRef = useRef<number | undefined>(intensity);
  const configRef = useRef<MascotConfig>(config);
  const storeRef = useRef(store);
  stateRef.current = state;
  intensityRef.current = intensity;
  configRef.current = config;
  storeRef.current = store;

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

      const s =
        stateRef.current ?? deriveMascotState(storeRef.current?.copilot, signals, now);
      const i =
        intensityRef.current ??
        (stateRef.current ? 0 : deriveIntensity(storeRef.current?.copilot, signals, now, configRef.current));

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
    };
  }, []);

  return <canvas ref={canvasRef} className={className} aria-hidden="true" />;
}
