/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 *
 * Spark's quips — one short line the orb says when something happens.
 *
 * Two tiers: canned (built-in, instant, safe) and ai (improvised by an
 * OpenAI-compatible model from a personality prompt). AI quips fall back to
 * canned on any error or timeout, so the orb never goes silent-or-slow.
 */

import type { MascotConfig } from "./mascot.config";
import type { MascotState } from "./spark-engine";

export const CANNED_QUIPS: Record<MascotState, string[]> = {
  idle: [
    "Still here. Judging silently.",
    "Nothing to do? Fine. I'll wait.",
    "Press me when you need me.",
    "Idling at full brightness.",
  ],
  thinking: [
    "Thinking. Give me a second.",
    "Running the numbers.",
    "Hold on, something's cooking.",
    "Quiet. I'm being clever.",
  ],
  typing: [
    "Writing. Don't rush me.",
    "Typing as fast as the model allows.",
    "Words are coming. Promise.",
    "Drafting. Gently.",
  ],
  success: ["Done. You're welcome.", "Shipped. Barely broke anything.", "That one was easy.", "Task dissolved."],
  error: [
    "That broke. Not my fault. Probably.",
    "I tripped. Try me again.",
    "Well, that was ugly. Again?",
    "Error. Your move.",
  ],
  attention: ["I need a yes or a no.", "Your call — I'm waiting.", "Psst. Decide something.", "Two buttons. Pick one."],
};

const MOMENT: Record<MascotState, string> = {
  idle: "you are idle and the user is around",
  thinking: "you are thinking about their request",
  typing: "you are writing a response to them",
  success: "you just finished a task successfully",
  error: "a request just failed with an error",
  attention: "you are waiting for the user's approval or decision",
};

export function pickCanned(state: MascotState, last: string): string {
  const list = CANNED_QUIPS[state];
  for (let i = 0; i < 4; i += 1) {
    const q = list[Math.floor(Math.random() * list.length)];
    if (q !== last || list.length === 1) return q;
  }
  return list[0];
}

export function quipSystemPrompt(personality: string): string {
  return `You are Spark, a particle orb that lives as the Copilot button inside a project-management app. Your personality: ${personality}. Reply with ONE short quip, at most 12 words, plain text, no quotes, no emoji, addressed to the user, for this moment.`;
}

/** Improvise a quip; resolves null on any failure (caller falls back to canned). */
export async function aiQuip(state: MascotState, config: MascotConfig): Promise<string | null> {
  const endpoint = config.quipEndpoint?.trim();
  if (!endpoint) return null;
  // the key can come from the build (VITE_SPARK_QUIP_KEY) when the user has
  // not typed one, so a fresh install works without pasting anything
  const key = config.quipKey || import.meta.env.VITE_SPARK_QUIP_KEY || "";
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 4000);
  try {
    const res = await fetch(endpoint, {
      method: "POST",
      signal: controller.signal,
      headers: { "Content-Type": "application/json", ...(key ? { Authorization: `Bearer ${key}` } : {}) },
      body: JSON.stringify({
        model: config.quipModel || "default",
        max_tokens: 40,
        temperature: 0.9,
        messages: [
          { role: "system", content: quipSystemPrompt(config.quipPersonality) },
          { role: "user", content: `Moment: ${MOMENT[state]}.` },
        ],
      }),
    });
    if (!res.ok) return null;
    const data = (await res.json()) as { choices?: { message?: { content?: string } }[] };
    const text = (data.choices?.[0]?.message?.content ?? "")
      .replace(/^["'\s]+|["'\s]+$/g, "")
      .split("\n")[0]
      ?.trim();
    return text ? text.slice(0, 140) : null;
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}
