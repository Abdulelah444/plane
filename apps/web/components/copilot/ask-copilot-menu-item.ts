/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { AiStar1Outline } from "@makeplane/propel/icons";
import type { TContextMenuItem } from "@plane/blocks/context-menu";
// hooks
import { useCopilot } from "@/hooks/store/use-copilot";
// local imports
import {
  useCopilotAskPrompt,
  useCopilotInlineEnabled,
  useCopilotInlineTarget,
  type TCopilotTarget,
} from "./use-copilot-inline";

/** Build the prompt a row menu sends, from the entity the menu was opened on. */
export type TAskCopilotPrompt = (target: TCopilotTarget) => string;

/**
 * A ready-to-append "Ask copilot about this" row for a context menu or a
 * quick-actions menu. It names the entity on screen ("Ask copilot about
 * OWNIT-12") using the copilot's live screen context, opens the panel with a
 * matching prompt, and disappears entirely when the inline entry points are off.
 *
 * Returns `null` when there is no row to add (the switch is off, or nothing is
 * on screen to name), so callers can spread it in without a guard.
 *
 * `liveTarget` names the entity the row was opened on, for menus that can open on
 * something other than the screen's top context layer — a work item row in a
 * list opens its menu while the *list* is what is on screen. It is still read
 * through the switch, so a named target never shows when entries are off.
 */
export function useAskCopilotMenuItem(
  prompt?: TAskCopilotPrompt,
  liveTarget?: TCopilotTarget
): TContextMenuItem | null {
  const { focus } = useCopilot();
  const screensAsk = useCopilotAskPrompt();
  const ask = prompt ?? screensAsk;
  const enabled = useCopilotInlineEnabled();
  const screenTarget = useCopilotInlineTarget();
  const target = liveTarget ?? screenTarget;

  if (!enabled || !target) return null;
  return {
    key: "ask-copilot",
    title: `Ask copilot about ${target.label}`,
    icon: AiStar1Outline,
    action: () => focus(ask(target)),
  };
}
