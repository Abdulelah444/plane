/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useTranslation } from "@plane/i18n";
// hooks
import { useCopilot } from "@/hooks/store/use-copilot";
import { useCopilotContextStore } from "@/hooks/store/use-copilot-context";
import type { TCopilotInlineSurface } from "@/store/copilot.store";
// local imports
import { copilotAskPrompt } from "./copilot-ask-prompts";

/**
 * What the copilot is looking at right now, as a one-line reference the entry
 * points (row menus, comment actions, the create form) name themselves after:
 * the most-specific screen layer's title, with its identifier when it has one
 * (so a menu can say `Ask copilot about OWNIT-12`).
 */
export type TCopilotTarget = {
  title: string;
  /** `PROJ-12`, a page name, a module name — whatever names the entity on screen. */
  label: string;
  /** The item's type, e.g. `work_item`, for callers that act differently per type. */
  type: string;
};

const normalise = (value: unknown): string | undefined => {
  if (typeof value !== "string") return undefined;
  const trimmed = value.trim();
  return trimmed.length > 0 ? trimmed : undefined;
};

/** Read the top of a screen-context payload as a target; `undefined` when nothing is on screen. */
export function copilotTargetFrom(context: Record<string, unknown> | undefined): TCopilotTarget | undefined {
  const screen = context?.screen;
  if (!Array.isArray(screen) || screen.length === 0) return undefined;
  const first = screen[0] as Record<string, unknown> | undefined;
  if (!first) return undefined;
  const summary = (first.summary ?? {}) as Record<string, unknown>;
  const title = normalise(first.title);
  const identifier = normalise(summary.identifier);
  const label = identifier ?? title;
  if (!label) return undefined;
  return { title: title ?? label, label, type: typeof first.type === "string" ? first.type : "unknown" };
}

/** Whether one inline surface is on for this person right now (workspace allows it, they kept it on). */
export function useCopilotSurface(surface: TCopilotInlineSurface): boolean {
  const { surfaces } = useCopilot();
  return surfaces[surface];
}

/** Whether the inline entry points are on for this person right now. */
export function useCopilotInlineEnabled(): boolean {
  return useCopilotSurface("inlineEntries");
}

/**
 * The live screen target, or `undefined` when the copilot's inline entry points
 * are switched off for this person (or by a workspace admin).
 *
 * Entry points read it before rendering: one hook, one answer, so every surface
 * honours the same switch and the settings screen flips them all at once.
 */
export function useCopilotInlineTarget(): TCopilotTarget | undefined {
  const enabled = useCopilotInlineEnabled();
  const contextStore = useCopilotContextStore();
  if (!enabled) return undefined;
  return copilotTargetFrom(contextStore.payload as Record<string, unknown>);
}

/** The prompt an entry point pre-fills for a target: named after the surface type. */
export function useCopilotAskPrompt(): (target: TCopilotTarget) => string {
  const { t } = useTranslation();
  return (target: TCopilotTarget) => copilotAskPrompt(t, target.label, target.type);
}
