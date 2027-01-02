/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 *
 * Spark mascot — configuration schema.
 *
 * Every knob the engine reads lives here, so the settings UI and a coding
 * agent edit the same contract. The UI enforces the ranges; the engine
 * clamps defensively anyway.
 */

export type MascotPalette = "cyan-violet" | "ember" | "ocean" | "mono";

export interface MascotColors {
  idle: string;
  thinking: string;
  typing: string;
  success: string;
  error: string;
  /** approval / suggestion waiting — amber by default */
  attention: string;
}

export type MascotIntensityCurve = "linear" | "aggressive" | "logarithmic";

export interface MascotConfig {
  // ---- simple (the five most users see) ----
  /** 0.5 – 3 : overall particle scale. */
  particleSize: number;
  /** 0.3 – 2 : brightness of the core and halo. */
  glow: number;
  /** 0 – 2 : how much it moves when idle (0 = nearly still, 2 = always energetic). */
  liveliness: number;
  /** 0 – 2 : how violently work-intensity drives the pulse. Higher = faster/stronger under load. */
  sensitivity: number;
  palette: MascotPalette;

  // ---- motion ----
  /** 0.2 – 3 : rotation speed of the particle field. */
  swirlSpeed: number;
  /** 0.3 – 3 : how fast state morphs settle (slow = dreamy, fast = snappy). */
  transitionSpeed: number;
  /** 0 – 2 : motion-blur length (0 = crisp dots, 2 = long comet streaks). */
  trailLength: number;
  /** 0 – 2 : pseudo-3D depth — near particles orbit faster and brighter (0 = flat). */
  depth: number;
  /** 0 – 2 : spread of size/brightness between particles (0 = uniform wash). */
  variety: number;

  // ---- reactions (the transients) ----
  /** 0.5 – 2 : how violent success/error impulses are. */
  reactionStrength: number;
  /** 0.5 – 3 seconds : how long a reaction takes to settle. */
  decayTime: number;
  /** 0 – 2 : error-specific, how far particles fly apart. */
  scatterAmount: number;

  // ---- color ----
  colors: MascotColors;
  /** 0 – 1 : how much the color changes between states (0 = one color always, 1 = full shift). */
  colorShiftStrength: number;

  // ---- life ----
  /** Idle particles now and then gather into a shape (spark, triangle, Pokéball, person, car, bolt). */
  formations: boolean;

  // ---- advanced ----
  /** 200 – 1200 : particle density (quality vs perf). */
  particleCount: number;
  intensityCurve: MascotIntensityCurve;
  /** tokens/sec that maps to full intensity. */
  maxWorkThreshold: number;
  /** Respect prefers-reduced-motion: damps the swirl, keeps gentle fades. */
  reducedMotion: boolean;
  /** 24 – 120 : launcher orb size in px. */
  size: number;

  // ---- quips ----
  /** off = silent · canned = built-in one-liners · ai = improvised by a model. */
  quips: QuipMode;
  /** Personality for the quips, e.g. "dry, sharp, affectionately cheeky". */
  quipPersonality: string;
  /** OpenAI-compatible chat endpoint for ai quips (empty = fall back to canned). */
  quipEndpoint: string;
  quipModel: string;
  quipKey: string;
}

export type QuipMode = "off" | "canned" | "ai";

export const PALETTES: Record<MascotPalette, MascotColors> = {
  "cyan-violet": {
    idle: "#22d3ee",
    thinking: "#8b5cf6",
    typing: "#fbbf24",
    success: "#34d399",
    error: "#ef4444",
    attention: "#f59e0b",
  },
  ember: {
    idle: "#fb923c",
    thinking: "#f472b6",
    typing: "#fbbf24",
    success: "#4ade80",
    error: "#ef4444",
    attention: "#fbbf24",
  },
  ocean: {
    idle: "#38bdf8",
    thinking: "#818cf8",
    typing: "#7dd3fc",
    success: "#2dd4bf",
    error: "#fb7185",
    attention: "#f59e0b",
  },
  mono: {
    idle: "#e5e7eb",
    thinking: "#9ca3af",
    typing: "#f9fafb",
    success: "#a7f3d0",
    error: "#fca5a5",
    attention: "#fcd34d",
  },
};

export const DEFAULT_MASCOT_CONFIG: MascotConfig = {
  particleSize: 1,
  glow: 1,
  liveliness: 1,
  sensitivity: 1,
  palette: "cyan-violet",
  swirlSpeed: 1,
  transitionSpeed: 1,
  trailLength: 1,
  depth: 1,
  variety: 1,
  reactionStrength: 1,
  decayTime: 1.5,
  scatterAmount: 1,
  colors: PALETTES["cyan-violet"],
  colorShiftStrength: 1,
  particleCount: 700,
  intensityCurve: "linear",
  maxWorkThreshold: 40,
  reducedMotion: false,
  formations: true,
  size: 80,
  quips: "ai",
  quipPersonality: "dry, sharp, affectionately cheeky — never mean",
  // the homelab LiteLLM; when empty, or on any failure, quips fall back to canned
  quipEndpoint: "http://192.168.88.25:4000/v1/chat/completions",
  quipModel: "deepseek-v4.1-flash",
  quipKey: "",
};
