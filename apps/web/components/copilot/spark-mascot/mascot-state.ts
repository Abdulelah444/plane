/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 *
 * Derives the mascot's state and work-intensity from the copilot store.
 *
 *  state      idle | thinking | typing | success | error | attention
 *  intensity  0..1 — from tokens/sec (streamTick), so the pulse scales
 *             with how hard the copilot is actually working.
 */

import type { ICopilotStore } from "@/store/copilot.store";
import type { MascotConfig } from "./mascot.config";
import type { MascotState } from "./spark-engine";

export interface MascotSignals {
  lastTurnId: string | null;
  reactionUntil: number;
  lastTick: number;
  lastSampleAt: number;
  rate: number;
}

export function createSignals(): MascotSignals {
  return { lastTurnId: null, reactionUntil: 0, lastTick: 0, lastSampleAt: 0, rate: 0 };
}

const REACTION_HOLD_MS = 1500;

/** Map the copilot store onto a mascot state. */
export function deriveMascotState(copilot: ICopilotStore | undefined, sig: MascotSignals, now: number): MascotState {
  if (!copilot) return "idle";
  const turns = copilot.turns ?? [];
  const last = turns.length > 0 ? turns[turns.length - 1] : undefined;
  const ls = last?.state;

  // completion / failure are reactions: hold briefly, then settle back to idle
  if (ls === "complete" || ls === "error") {
    const id = (last as { id?: string } | undefined)?.id ?? `turn-${turns.length}`;
    if (id !== sig.lastTurnId) {
      sig.lastTurnId = id;
      sig.reactionUntil = now + REACTION_HOLD_MS;
    }
    if (now < sig.reactionUntil) return ls === "error" ? "error" : "success";
    return "idle";
  }

  // a new turn started — reset the reaction tracker
  if (ls === "streaming") sig.lastTurnId = (last as { id?: string } | undefined)?.id ?? null;

  // the copilot needs you (an approval or a suggestion is waiting) and the
  // panel is closed — nudge, don't alarm. Once the panel is open the user is
  // already looking at it, so the orb goes back to its ordinary state.
  const waiting = Boolean(copilot.needsAttention) || (copilot.pendingSuggestionCount ?? 0) > 0;
  if (waiting && !copilot.isOpen) return "attention";

  if (copilot.isStreaming) return "typing";
  if (copilot.isLoadingSession || ls === "streaming") return "thinking";
  return "idle";
}

/**
 * Map token throughput onto 0..1. Samples streamTick every ~250ms and keeps
 * an EMA so the value moves smoothly rather than jumping per token.
 */
export function deriveIntensity(
  copilot: ICopilotStore | undefined,
  sig: MascotSignals,
  now: number,
  config: MascotConfig
): number {
  if (!copilot) return 0;
  const tick = copilot.streamTick ?? 0;

  if (sig.lastSampleAt === 0) {
    sig.lastSampleAt = now;
    sig.lastTick = tick;
    return 0;
  }

  if (now - sig.lastSampleAt >= 250) {
    const seconds = Math.max(0.001, (now - sig.lastSampleAt) / 1000);
    const instant = (tick - sig.lastTick) / seconds;
    sig.rate = sig.rate * 0.6 + Math.max(0, instant) * 0.4;
    sig.lastTick = tick;
    sig.lastSampleAt = now;
  }

  // decay toward 0 when nothing is streaming
  if (!copilot.isStreaming) sig.rate *= 0.9;

  const raw = clamp01(sig.rate / Math.max(1, config.maxWorkThreshold));
  if (config.intensityCurve === "aggressive") return Math.pow(raw, 0.6);
  if (config.intensityCurve === "logarithmic") return raw <= 0 ? 0 : Math.log10(1 + 9 * raw);
  return raw;
}

const clamp01 = (v: number) => (v < 0 ? 0 : v > 1 ? 1 : v);
