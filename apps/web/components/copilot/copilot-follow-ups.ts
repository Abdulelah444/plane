/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { TAICopilotToolResult } from "@plane/types";

/** The translation function the copilot components pass around (from ``useTranslation``). */
export type TTranslator = (key: string, params?: Record<string, unknown>) => string;

/** The 2–3 things a finished assistant turn offers as a one-tap follow-up. */
export type TCopilotSuggestionInput = {
  /** The assistant's answer text, used only to tell a question from a statement. */
  content: string;
  /** The read-tool lookups the turn made, for "dig into these items" follow-ups. */
  toolResults: Pick<TAICopilotToolResult, "tool" | "result">[];
  /** The write tools the turn proposed (e.g. ``create_work_items``), not the cards. */
  proposedTools: string[];
  /** The screen-context label of the turn (e.g. "OWNIT-12"), when one was attached. */
  contextLabel?: string;
};

/** How many suggestions a settled answer offers: at most three, never fewer than two. */
export const MAX_FOLLOW_UPS = 3;

/**
 * A cheap read of a tool result: whether anything came back at all. Used to pick
 * "dig into what you found" over "search again when nothing matched".
 */
function hasRows(result: Record<string, unknown> | undefined): boolean {
  if (!result) return false;
  for (const value of Object.values(result)) {
    if (Array.isArray(value) && value.length > 0) return true;
  }
  const count = result.count ?? result.total ?? result.total_count;
  return typeof count === "number" && count > 0;
}

/** The two or three follow-up prompts for a settled answer, in priority order.
 *
 * Rule-based on purpose: it reads what the turn actually did (which tools ran,
 * what it proposed, where it answered) instead of paying for a second model
 * call after every answer. The list is deterministic and always non-empty, so
 * the panel can show it without a loading state. When the surface is switched
 * off for the person or the workspace, the panel simply does not render it.
 */
export function copilotFollowUps(t: TTranslator, input: TCopilotSuggestionInput): string[] {
  const out: string[] = [];
  const add = (key: string, params?: Record<string, unknown>) => {
    if (out.length >= MAX_FOLLOW_UPS) return;
    const text = t(key, params);
    if (!out.includes(text)) out.push(text);
  };

  // What the turn did drives the first pick: a proposal invites approval
  // follow-ups, a lookup invites digging into what it read.
  const wrote = input.proposedTools.length > 0;
  const readSomething = input.toolResults.some((entry) => hasRows(entry.result));

  if (wrote) {
    add("copilot.follow_ups.did_everything_apply");
    add("copilot.follow_ups.undo_or_change");
  } else if (readSomething) {
    add("copilot.follow_ups.dig_into_items");
    add("copilot.follow_ups.narrow_the_search");
  }

  // An answer that asked a question is waiting on the user: suggest an answer.
  if (input.content.trim().endsWith("?")) {
    add("copilot.follow_ups.answer_the_question");
  }

  // An answer that pointed at the open item invites acting on it.
  const focus = input.contextLabel?.trim();
  if (focus) {
    if (wrote) add("copilot.follow_ups.what_next", { name: focus });
    else add("copilot.follow_ups.act_on_this", { name: focus });
  }

  // A plain read/no-op answer: offer the generic next steps.
  if (!wrote && !readSomething) {
    add("copilot.follow_ups.turn_into_items");
    add("copilot.follow_ups.shorten_the_answer");
  } else {
    add("copilot.follow_ups.shorten_the_answer");
  }

  // Two is the floor: never leave a finished answer with a single chip.
  if (out.length < 2) add("copilot.follow_ups.what_next", focus ? { name: focus } : undefined);

  return out.slice(0, MAX_FOLLOW_UPS);
}
