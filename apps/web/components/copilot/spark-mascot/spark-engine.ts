/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 *
 * Spark — a procedural particle mascot engine.
 *
 * One persistent particle field; every visual parameter (color, radius,
 * swirl, energy, pulse, emission, rise, jitter) is interpolated each frame,
 * so states morph into each other instead of cutting. Work intensity scales
 * the pulse, so heavy work pulses harder while it runs.
 *
 * Life on top of the state machine:
 *  - idle life: a periodic shimmer ripples through the field so idle never
 *    reads as a loop
 *  - deep work: thinking for a long time settles into a slower, heavier rhythm
 *  - choreography: entering/leaving a reaction bursts outward or regathers
 *  - pointer: particles lean toward the cursor, a press kicks them outward,
 *    and dragging leaves a comet-like wake
 */

import type { MascotConfig } from "./mascot.config";
import { DEFAULT_MASCOT_CONFIG } from "./mascot.config";

export type MascotState = "idle" | "thinking" | "typing" | "success" | "error" | "attention";

type RGB = [number, number, number];

interface Params {
  c: RGB;
  radius: number;
  swirl: number;
  energy: number;
  amp: number;
  freq: number;
  core: number;
  emit: number;
  rise: number;
  jitter: number;
  ring: number;
}

interface Particle {
  /** base radius 0..1 */
  r: number;
  /** base angle */
  ang: number;
  /** angular speed (inner particles rotate faster) */
  spd: number;
  /** phase offset */
  ph: number;
  /** base size */
  sz: number;
  /** color/brightness variance */
  cc: number;
  /** depth 0 (far) .. 1 (near) — near particles move faster and read brighter */
  z: number;
  /** 0 dust · 1 ember (brighter, larger) · 2 spark (white) */
  cls: 0 | 1 | 2;
}

const BASE: Record<MascotState, Omit<Params, "c">> = {
  idle: {
    radius: 1.0,
    swirl: 1.0,
    energy: 0.55,
    amp: 0.06,
    freq: 0.5,
    core: 0.85,
    emit: 0,
    rise: 0,
    jitter: 0,
    ring: 0,
  },
  thinking: {
    radius: 0.62,
    swirl: 2.6,
    energy: 0.85,
    amp: 0.12,
    freq: 1.5,
    core: 1.35,
    emit: 0,
    rise: 0,
    jitter: 0,
    ring: 1,
  },
  typing: {
    radius: 0.95,
    swirl: 0.15,
    energy: 1.0,
    amp: 0.3,
    freq: 2.2,
    core: 1.1,
    emit: 0.6,
    rise: 0,
    jitter: 0,
    ring: 0,
  },
  success: {
    radius: 1.12,
    swirl: 1.2,
    energy: 1.25,
    amp: 0.3,
    freq: 1.6,
    core: 1.3,
    emit: 0.3,
    rise: 1,
    jitter: 0,
    ring: 0,
  },
  error: {
    radius: 0.92,
    swirl: 0.8,
    energy: 1.15,
    amp: 0.34,
    freq: 5,
    core: 0.75,
    emit: 0.2,
    rise: 0,
    jitter: 1,
    ring: 0,
  },
  // the copilot needs you: an approval or a suggestion is waiting. Amber and
  // slow, so it reads as a nudge rather than an alarm (that is error's job).
  attention: {
    radius: 0.9,
    swirl: 0.5,
    energy: 0.7,
    amp: 0.18,
    freq: 0.6,
    core: 1.0,
    emit: 0.15,
    rise: 0,
    jitter: 0,
    ring: 1,
  },
};

const ATTENTION_FALLBACK = "#f59e0b";
/** seconds of thinking before the deep-work rhythm starts / is fully in */
const DEEP_WORK_AFTER_S = 10;
const DEEP_WORK_RAMP_S = 4;
/** seconds between idle shimmers */
const SHIMMER_PERIOD_S = 9;
const SHIMMER_LEN_S = 1.8;

/** Shapes the idle field gathers into. Glyph shapes depend on the OS emoji font;
 * drawn shapes are font-independent. */
const FORMATIONS: Record<string, (g: CanvasRenderingContext2D, S: number) => void> = {
  // four-point concave star — the "AI spark"
  spark: (g, S) => {
    const c = S / 2;
    const R = S * 0.46;
    const r = S * 0.1;
    g.beginPath();
    g.moveTo(c, c - R);
    g.quadraticCurveTo(c + r, c - r, c + R, c);
    g.quadraticCurveTo(c + r, c + r, c, c + R);
    g.quadraticCurveTo(c - r, c + r, c - R, c);
    g.quadraticCurveTo(c - r, c - r, c, c - R);
    g.fill();
  },
  triangle: (g, S) => {
    g.beginPath();
    g.moveTo(S / 2, S * 0.1);
    g.lineTo(S * 0.9, S * 0.85);
    g.lineTo(S * 0.1, S * 0.85);
    g.closePath();
    g.stroke();
  },
  pokeball: (g, S) => {
    const c = S / 2;
    const R = S * 0.42;
    g.lineWidth = 5;
    g.beginPath();
    g.arc(c, c, R, 0, Math.PI * 2);
    g.stroke();
    g.beginPath();
    g.moveTo(c - R, c);
    g.lineTo(c + R, c);
    g.stroke();
    g.beginPath();
    g.arc(c, c, S * 0.1, 0, Math.PI * 2);
    g.stroke();
  },
  person: (g, S) => drawEmoji(g, S, "🧍"),
  car: (g, S) => drawEmoji(g, S, "🚗"),
  bolt: (g, S) => drawEmoji(g, S, "⚡"),
};
const FORMATION_NAMES = Object.keys(FORMATIONS);
/** Reactions gather into a glyph for their short hold. */
const STATE_GLYPHS: Partial<Record<MascotState, string>> = { success: "✓", attention: "!", error: "×" };

function drawEmoji(g: CanvasRenderingContext2D, S: number, glyph: string): void {
  g.font = `${Math.round(S * 0.85)}px "Segoe UI Emoji","Noto Color Emoji","Apple Color Emoji",sans-serif`;
  g.textAlign = "center";
  g.textBaseline = "middle";
  g.fillText(glyph, S / 2, S / 2 + S * 0.03);
}

function drawGlyph(g: CanvasRenderingContext2D, S: number, glyph: string): void {
  g.font = `bold ${Math.round(S * 0.82)}px system-ui, sans-serif`;
  g.textAlign = "center";
  g.textBaseline = "middle";
  g.fillText(glyph, S / 2, S / 2 + S * 0.03);
}

const sampleCache = new Map<string, Float32Array>();
/** Sample `count` points from a shape's opaque pixels, normalised to −1..1. */
function sampleShape(key: string, draw: (g: CanvasRenderingContext2D, S: number) => void, count: number): Float32Array {
  const cached = sampleCache.get(key);
  if (cached) return cached;
  let out = new Float32Array(0);
  try {
    const S = 64;
    const c = document.createElement("canvas");
    c.width = S;
    c.height = S;
    const g = c.getContext("2d");
    if (g) {
      g.fillStyle = "#fff";
      g.strokeStyle = "#fff";
      g.lineWidth = 4;
      g.lineCap = "round";
      g.lineJoin = "round";
      draw(g, S);
      const d = g.getImageData(0, 0, S, S).data;
      const px: number[] = [];
      for (let y = 0; y < S; y += 1)
        for (let x = 0; x < S; x += 1)
          if (d[(y * S + x) * 4 + 3] > 120) px.push(((x + 0.5) / S) * 2 - 1, ((y + 0.5) / S) * 2 - 1);
      if (px.length >= 40) {
        const r = seededRandom(11);
        out = new Float32Array(count * 2);
        for (let i = 0; i < count; i += 1) {
          const k = Math.floor((r() * px.length) / 2) * 2;
          out[i * 2] = px[k];
          out[i * 2 + 1] = px[k + 1];
        }
      }
    }
  } catch {
    // ignore — the shape is simply skipped
  }
  sampleCache.set(key, out);
  return out;
}

const easeOut = (t: number) => 1 - Math.pow(1 - clamp(t, 0, 1), 3);
const easeIn = (t: number) => Math.pow(clamp(t, 0, 1), 3);

const clamp = (v: number, min: number, max: number) => (v < min ? min : v > max ? max : v);
const lerp = (a: number, b: number, t: number) => a + (b - a) * t;

function hexToRgb(hex: string): RGB {
  const h = hex.replace("#", "");
  const n = parseInt(
    h.length === 3
      ? h
          .split("")
          .map((c) => c + c)
          .join("")
      : h,
    16
  );
  return [((n >> 16) & 255) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255];
}

function makeSprite(size: number): HTMLCanvasElement {
  const c = document.createElement("canvas");
  c.width = size;
  c.height = size;
  const ctx = c.getContext("2d");
  if (!ctx) return c;
  const half = size / 2;
  const g = ctx.createRadialGradient(half, half, 0, half, half, half);
  g.addColorStop(0, "rgba(255,255,255,1)");
  g.addColorStop(0.35, "rgba(255,255,255,0.55)");
  g.addColorStop(1, "rgba(255,255,255,0)");
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, size, size);
  return c;
}

export class SparkEngine {
  private config: MascotConfig;
  private particles: Particle[] = [];
  private cur: Params;
  private time = 0;

  private spriteWhite: HTMLCanvasElement;
  private spriteTinted: HTMLCanvasElement;
  private tintCtx: CanvasRenderingContext2D | null = null;
  private tintKey = "";
  private spriteLight: HTMLCanvasElement;
  private lightCtx: CanvasRenderingContext2D | null = null;
  private lightKey = "";

  // ---- life ----
  private lastState: MascotState = "idle";
  private stateSince = 0;
  /** 0..1 strength of the current idle shimmer */
  private shimmer = 0;
  /** press / reaction impulse, decays */
  private kick = 0;
  /** choreographed burst (+, outward) or regather (−, inward), decays */
  private impulse = 0;
  /** pointer position in canvas px, and an eased 0..1 presence */
  private pointer: { x: number; y: number } | null = null;
  private pointerIn = 0;
  /** launcher drag velocity, px/s (set each frame by the host) */
  private dragV = { x: 0, y: 0 };

  // ---- formations: the field gathers into a shape, holds, dissolves ----
  private formation: {
    key: string;
    pts: Float32Array;
    started: number;
    seek: number;
    holdEnd: number;
    end: number;
  } | null = null;
  /** 0..1 how far the particles are pulled into the formation */
  private formationW = 0;
  private nextFormationAt = 5;
  private rnd = seededRandom(7);

  constructor(config: MascotConfig = DEFAULT_MASCOT_CONFIG) {
    this.config = config;
    this.cur = this.paramsFor("idle", 0);
    this.initParticles();
    this.spriteWhite = makeSprite(64);
    this.spriteTinted = document.createElement("canvas");
    this.spriteTinted.width = 64;
    this.spriteTinted.height = 64;
    this.tintCtx = this.spriteTinted.getContext("2d");
    this.spriteLight = document.createElement("canvas");
    this.spriteLight.width = 64;
    this.spriteLight.height = 64;
    this.lightCtx = this.spriteLight.getContext("2d");
  }

  private initParticles(): void {
    const n = clamp(Math.round(this.config.particleCount), 200, 1200);
    const rnd = seededRandom(42);
    this.particles = [];
    for (let i = 0; i < n; i += 1) {
      const base = rnd();
      this.particles.push({
        r: Math.pow(rnd(), 0.58),
        ang: rnd() * Math.PI * 2,
        spd: 0.45 / (0.22 + base),
        ph: rnd() * Math.PI * 2,
        sz: 1.5 + rnd() * 1.5,
        cc: rnd(),
        z: rnd(),
        cls: (rnd() < 0.65 ? 0 : rnd() < 0.85 ? 1 : 2) as 0 | 1 | 2,
      });
    }
  }

  setConfig(config: MascotConfig): void {
    const countChanged = Math.round(config.particleCount) !== Math.round(this.config.particleCount);
    this.config = config;
    if (countChanged) this.initParticles();
  }

  // ---- interaction (the host wires these to pointer / drag events) ----

  /** Pointer position relative to the canvas, or null when it leaves. */
  setPointer(x: number | null, y: number | null): void {
    this.pointer = x === null || y === null ? null : { x, y };
  }

  /** A press: particles kick outward and brighten briefly. */
  press(): void {
    if (this.config.reducedMotion) return;
    this.kick = 1;
  }

  /** Launcher drag velocity in px/s — outer particles lag behind it (a wake). */
  setMotion(vx: number, vy: number): void {
    this.dragV.x = vx;
    this.dragV.y = vy;
  }

  private colorFor(state: MascotState): RGB {
    const { colors, colorShiftStrength } = this.config;
    const idle = hexToRgb(colors.idle);
    const target = hexToRgb(colors[state] ?? (state === "attention" ? ATTENTION_FALLBACK : colors.idle));
    const t = clamp(colorShiftStrength, 0, 1);
    return [lerp(idle[0], target[0], t), lerp(idle[1], target[1], t), lerp(idle[2], target[2], t)];
  }

  /** Compute the target parameters for a state + intensity. */
  private paramsFor(state: MascotState, intensity: number): Params {
    const cfg = this.config;
    const base = BASE[state];
    const i = clamp(intensity * clamp(cfg.sensitivity, 0, 2), 0, 1);

    const p: Params = {
      c: this.colorFor(state),
      radius: base.radius,
      swirl: base.swirl * cfg.swirlSpeed,
      energy: base.energy,
      amp: base.amp,
      freq: base.freq,
      core: base.core,
      emit: base.emit,
      rise: base.rise * cfg.reactionStrength,
      jitter: base.jitter * (state === "error" ? cfg.scatterAmount : 1) * cfg.reactionStrength,
      ring: base.ring,
    };

    if (state === "typing") {
      // writing does NOT spin — it pumps: a strong breathing pulse plus an
      // outward emission, so it reads differently from thinking's spin
      p.energy = lerp(1.0, 1.7, i);
      p.amp = lerp(0.3, 0.55, i);
      p.freq = lerp(2.0, 4.5, i);
      p.core = lerp(1.1, 1.4, i);
      p.emit = lerp(0.5, 0.95, i);
      p.radius = lerp(0.95, 1.05, i);
    } else if (state === "thinking") {
      // deep work: after a while the frantic spin settles into a slow, heavy
      // rhythm, so a long think never reads as "stuck"
      const deep = clamp((this.time - this.stateSince - DEEP_WORK_AFTER_S) / DEEP_WORK_RAMP_S, 0, 1);
      p.freq = lerp(p.freq, 0.45, deep);
      p.swirl *= 1 - 0.35 * deep;
      p.energy *= 1 - 0.15 * deep;
      p.radius = lerp(p.radius, 0.72, deep);
    } else if (state === "idle") {
      const liv = clamp(cfg.liveliness, 0, 2);
      p.energy = base.energy * (0.4 + 0.6 * liv);
      // idle life: every few seconds a shimmer ripples out through the field
      const cycle = this.time % SHIMMER_PERIOD_S;
      this.shimmer = cycle < SHIMMER_LEN_S ? Math.sin((Math.PI * cycle) / SHIMMER_LEN_S) : 0;
      if (cfg.reducedMotion) this.shimmer = 0;
      p.energy *= 1 + 0.45 * this.shimmer * Math.min(liv, 1.5);
      p.swirl *= 1 + 0.6 * this.shimmer;
      p.amp += 0.06 * this.shimmer;
    } else {
      this.shimmer = 0;
    }

    if (cfg.reducedMotion) {
      p.swirl *= 0.3;
      p.energy *= 0.6;
      p.amp *= 0.4;
      p.jitter = 0;
    }

    return p;
  }

  /** Advance the simulation and ease the current params toward the target. */
  update(dt: number, state: MascotState, intensity: number): void {
    this.time += Math.min(dt, 0.05);
    if (state !== this.lastState) {
      // choreography: a reaction bursts outward; leaving one regathers the
      // scattered/bloomed particles back into the idle field
      this.impulse =
        state === "success"
          ? 0.55
          : state === "error"
            ? 0.8
            : state === "attention"
              ? 0.3
              : this.lastState === "success" || this.lastState === "error"
                ? -0.45
                : 0;
      this.lastState = state;
      this.stateSince = this.time;
      // a reaction gathers into its glyph for the length of its hold
      const glyph = STATE_GLYPHS[state];
      if (glyph && this.config.formations && !this.config.reducedMotion)
        this.startFormation(`glyph:${glyph}`, (g, S) => drawGlyph(g, S, glyph), 0.45, 1.25, 1.6);
      else if (this.formation?.key.startsWith("glyph:")) this.endFormation(0.4);
    }
    this.updateFormation(state);
    this.kick *= Math.exp(-dt * 4);
    this.impulse *= Math.exp(-dt * (this.impulse > 0 ? 2.2 : 3.5));
    this.pointerIn = lerp(this.pointerIn, this.pointer ? 1 : 0, 1 - Math.exp(-dt * 8));

    const target = this.paramsFor(state, intensity);
    const isReaction = state === "success" || state === "error";
    // reactions settle over decayTime; ordinary morphs over transitionSpeed
    const rateHz = isReaction
      ? 3 / clamp(this.config.decayTime, 0.5, 3)
      : 3 * clamp(this.config.transitionSpeed, 0.3, 3);
    const k = 1 - Math.exp(-dt * rateHz);
    const c = this.cur;
    c.c = [lerp(c.c[0], target.c[0], k), lerp(c.c[1], target.c[1], k), lerp(c.c[2], target.c[2], k)];
    c.radius = lerp(c.radius, target.radius, k);
    c.swirl = lerp(c.swirl, target.swirl, k);
    c.energy = lerp(c.energy, target.energy, k);
    c.amp = lerp(c.amp, target.amp, k);
    c.freq = lerp(c.freq, target.freq, k);
    c.core = lerp(c.core, target.core, k);
    c.emit = lerp(c.emit, target.emit, k);
    c.rise = lerp(c.rise, target.rise, k);
    c.jitter = lerp(c.jitter, target.jitter, k);
    c.ring = lerp(c.ring, target.ring, k);
  }

  /** Begin a formation: seek for `seek` s, hold until `holdEnd`, fully released by `end`. */
  private startFormation(
    key: string,
    draw: (g: CanvasRenderingContext2D, S: number) => void,
    seek: number,
    holdEnd: number,
    end: number
  ): void {
    const pts = sampleShape(key, draw, this.particles.length);
    if (pts.length === 0) return;
    this.formation = { key, pts, started: this.time, seek, holdEnd, end };
  }

  /** Start releasing now (hold over). */
  private endFormation(release: number): void {
    if (!this.formation) return;
    this.formation.holdEnd = this.time;
    this.formation.end = this.time + release;
  }

  private updateFormation(state: MascotState): void {
    const cfg = this.config;
    const f = this.formation;
    if (f) {
      const a = this.time - f.started;
      if (a >= f.end || f.pts.length === 0) {
        this.formation = null;
        this.formationW = 0;
        this.nextFormationAt = this.time + Math.max(4, 10 + this.rnd() * 6 - clamp(cfg.liveliness, 0, 2) * 2);
      } else {
        this.formationW =
          a < f.seek ? easeOut(a / f.seek) : a < f.holdEnd ? 1 : 1 - easeIn((a - f.holdEnd) / (f.end - f.holdEnd));
      }
      return;
    }
    this.formationW = 0;
    // idle life: now and then the field gathers into a shape
    if (state === "idle" && cfg.formations && !cfg.reducedMotion && this.time > this.nextFormationAt) {
      const name = FORMATION_NAMES[Math.floor(this.rnd() * FORMATION_NAMES.length)];
      this.startFormation(name, FORMATIONS[name], 1.1, 2.7, 3.7);
    }
  }

  private ensureTinted(c: RGB): void {
    const key = `${(c[0] * 255) | 0},${(c[1] * 255) | 0},${(c[2] * 255) | 0}`;
    if (key !== this.tintKey) {
      this.tintKey = key;
      this.tint(this.tintCtx, c);
    }
    // embers: the state colour lifted 55% toward white, so the field has two
    // materials instead of one flat wash
    const light: RGB = [lerp(c[0], 1, 0.55), lerp(c[1], 1, 0.55), lerp(c[2], 1, 0.55)];
    const lkey = `${(light[0] * 255) | 0},${(light[1] * 255) | 0},${(light[2] * 255) | 0}`;
    if (lkey !== this.lightKey) {
      this.lightKey = lkey;
      this.tint(this.lightCtx, light);
    }
  }

  private tint(ctx: CanvasRenderingContext2D | null, c: RGB): void {
    if (!ctx) return;
    ctx.clearRect(0, 0, 64, 64);
    ctx.globalCompositeOperation = "source-over";
    ctx.drawImage(this.spriteWhite, 0, 0);
    ctx.globalCompositeOperation = "source-in";
    ctx.fillStyle = `rgb(${(c[0] * 255) | 0},${(c[1] * 255) | 0},${(c[2] * 255) | 0})`;
    ctx.fillRect(0, 0, 64, 64);
    ctx.globalCompositeOperation = "source-over";
  }

  /** Draw one frame. Call with CSS-pixel dimensions (context already DPR-scaled). */
  draw(ctx: CanvasRenderingContext2D, w: number, h: number): void {
    if (w <= 0 || h <= 0) return;
    const cfg = this.config;
    const P = this.cur;
    const cx = w / 2;
    const cy = h / 2;
    const maxR = Math.min(w, h) * 0.37;
    // Authored against a 320px reference canvas and scaled to the actual size,
    // so the mascot reads the same at any size (launcher icon → panel hero).
    const scale = Math.min(w, h) / 320;
    const t = this.time;
    const pulse = 1 + P.amp * Math.sin(2 * Math.PI * P.freq * t);
    const glow = clamp(cfg.glow, 0.3, 2);
    const sizeScale = clamp(cfg.particleSize, 0.5, 3);
    const trailN = Math.max(1, Math.round(clamp(cfg.trailLength, 0, 2) * 2));
    const depth = clamp(cfg.depth ?? 1, 0, 2);
    const variety = clamp(cfg.variety ?? 1, 0, 2);
    const impulse = this.kick * 0.35 + this.impulse * 0.45;
    const wakeX = this.dragV.x * 0.02 * scale;
    const wakeY = this.dragV.y * 0.02 * scale;

    ctx.clearRect(0, 0, w, h);
    this.ensureTinted(P.c);

    ctx.globalCompositeOperation = "lighter";
    const fw = this.formationW;
    const fpts = this.formation?.pts ?? null;
    const nPts = fpts ? fpts.length / 2 : 0;
    for (let idx = 0; idx < this.particles.length; idx += 1) {
      const p = this.particles[idx];
      // depth: near particles orbit faster, slightly wider and rounder
      const dz = (p.z - 0.5) * 2;
      const zf = 1 + depth * 0.16 * dz;
      const ang = p.ang + t * p.spd * P.swirl * (0.5 + P.energy) * (1 + depth * 0.3 * dz);
      let rad = p.r * P.radius * maxR * zf * (1 + P.amp * 0.7 * Math.sin(2 * Math.PI * P.freq * t + p.ph));
      // idle shimmer: a ripple travelling out through the field
      if (this.shimmer > 0.01) rad += Math.sin(t * 6 - p.r * 7) * this.shimmer * 6 * scale;
      // press / reaction impulse: outward burst (+) or regather (−)
      rad *= 1 + impulse * p.r;
      const ca = Math.cos(ang);
      const sa = Math.sin(ang);
      const squash = 0.92 - depth * 0.1 * dz;
      let x = cx + ca * rad;
      let y = cy + sa * rad * squash;
      // emission drift (typing energy)
      const ed = P.emit * 26 * scale * (0.5 + 0.5 * Math.sin(t * 2.5 + p.ph));
      x += ca * ed;
      y += sa * ed * 0.92;
      // rise (success bloom)
      y -= P.rise * 30 * scale * (0.5 + 0.5 * Math.sin(t * 1.3 + p.ph));
      // jitter (error)
      x += Math.sin(t * 15 + p.ph) * P.jitter * 5 * scale;
      y += Math.cos(t * 13 + p.ph) * P.jitter * 5 * scale;
      // drag wake: the outer particles trail behind the motion
      x -= wakeX * p.r;
      y -= wakeY * p.r;
      // formation: ease toward this particle's slot in the shape
      if (fw > 0.001 && fpts && nPts > 0) {
        const j = (idx * 7919) % nPts;
        x = lerp(x, cx + fpts[j * 2] * maxR * 1.25, fw);
        y = lerp(y, cy + fpts[j * 2 + 1] * maxR * 1.25, fw);
      }
      // pointer lean: particles near the cursor are drawn toward it
      if (this.pointer && this.pointerIn > 0.01) {
        const pull = this.pointerIn * 0.14 * p.r;
        x += (this.pointer.x - x) * pull;
        y += (this.pointer.y - y) * pull;
      }

      // variety: spread brightness and size so the field is not one flat wash.
      // dust is dim and small, embers brighter and larger, sparks are white.
      const clsMul = p.cls === 0 ? 0.75 : p.cls === 1 ? 1.5 : 1.1;
      const spread = 1 - 0.3 * variety + 0.6 * variety * p.cc;
      const inten =
        (0.12 + 0.3 * p.cc) *
        clsMul *
        spread *
        (0.8 + 0.5 * p.z) *
        (1 - 0.55 * p.r) *
        P.energy *
        pulse *
        glow *
        (1 + Math.abs(impulse) * 0.4) *
        (1 + 0.35 * fw);
      const sprite = p.cls === 2 ? this.spriteWhite : p.cls === 1 ? this.spriteLight : this.spriteTinted;
      const clsSize = p.cls === 0 ? 0.8 : p.cls === 1 ? 1.35 : 1;
      // trail along the tangential motion direction
      const tx = -sa;
      const ty = ca * squash;
      const step = 1.5 * scale;
      for (let k = 0; k < trailN; k += 1) {
        const f = 1 - k * 0.26;
        const s = p.sz * f * clsSize * (0.85 + 0.3 * p.z * variety) * sizeScale * 6 * scale;
        ctx.globalAlpha = clamp(inten * f, 0, 1);
        ctx.drawImage(sprite, x - tx * k * step - s / 2, y - ty * k * step - s / 2, s, s);
      }
    }

    // orbit ring (thinking: fast violet; attention: a slow amber halo)
    if (P.ring > 0.05) {
      const rr = maxR * P.radius * (this.lastState === "attention" ? 1.08 : 0.8);
      const s = 2.6 * sizeScale * scale;
      const speed = this.lastState === "attention" ? 0.12 : 0.35;
      ctx.globalAlpha = clamp(
        (this.lastState === "attention" ? 0.45 : 0.3) * P.ring * glow * (0.7 + 0.3 * Math.sin(t * 2)),
        0,
        1
      );
      for (let k = 0; k < 80; k += 1) {
        const a = (2 * Math.PI * k) / 80 + t * speed;
        ctx.drawImage(this.spriteTinted, cx + Math.cos(a) * rr - s / 2, cy + Math.sin(a) * rr * 0.92 - s / 2, s, s);
      }
    }

    // core — brightness pulses with intensity
    // the core dims while a shape is held so the silhouette reads
    const cs = clamp(P.core * (1 + P.amp * Math.sin(2 * Math.PI * P.freq * t)) * glow, 0, 2) * (1 - 0.6 * fw);
    ctx.globalAlpha = 1;
    const rgb = `${(P.c[0] * 255) | 0},${(P.c[1] * 255) | 0},${(P.c[2] * 255) | 0}`;
    drawGlow(ctx, cx, cy, Math.min(w, h) * 0.05, `rgba(255,255,255,${clamp(0.9 * cs, 0, 1)})`);
    drawGlow(ctx, cx, cy, Math.min(w, h) * 0.14, `rgba(${rgb},${clamp(0.32 * cs, 0, 1)})`);
    drawGlow(ctx, cx, cy, Math.min(w, h) * 0.4, `rgba(${rgb},${clamp(0.06 * cs, 0, 1)})`);

    ctx.globalCompositeOperation = "source-over";
    ctx.globalAlpha = 1;
  }
}

function drawGlow(ctx: CanvasRenderingContext2D, x: number, y: number, r: number, color: string): void {
  const g = ctx.createRadialGradient(x, y, 0, x, y, Math.max(1, r));
  g.addColorStop(0, color);
  g.addColorStop(1, "rgba(0,0,0,0)");
  ctx.fillStyle = g;
  ctx.beginPath();
  ctx.arc(x, y, Math.max(1, r), 0, Math.PI * 2);
  ctx.fill();
}

/** Deterministic PRNG so the field is stable across frames. */
function seededRandom(seed: number): () => number {
  let s = seed % 2147483647;
  if (s <= 0) s += 2147483646;
  return () => {
    s = (s * 16807) % 2147483647;
    return (s - 1) / 2147483646;
  };
}
