/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useRef, useState } from "react";
// plane imports
import { useTranslation } from "@plane/i18n";
// local
import type { TCopilotTurn } from "@/store/copilot.store";

/** The translation function the copilot components pass around (from ``useTranslation``). */
type TTranslator = (key: string, params?: Record<string, unknown>) => string;

/** A compact transcript snapshot for announcing state transitions. */
export type TCopilotTurnSnapshot = {
  id: string;
  role: "user" | "assistant";
  state: string;
  /** Ids of cards currently waiting for the user's approval. */
  pendingActionIds: string[];
};

/** Reduce a turn list to the fields an announcement diff cares about. */
export const snapshotTurns = (turns: TCopilotTurn[]): TCopilotTurnSnapshot[] =>
  turns.map((turn) => ({
    id: turn.id,
    role: turn.role,
    state: turn.state,
    pendingActionIds: turn.actions.filter((action) => action.status === "waiting").map((action) => action.id),
  }));

/**
 * Announce a transition between two snapshots, or null when nothing changed.
 * Streaming deltas are deliberately ignored (content is not part of a snapshot),
 * so only a finished answer or a newly-requested approval is read aloud.
 */
export function copilotAnnouncement(
  previous: TCopilotTurnSnapshot[],
  next: TCopilotTurnSnapshot[],
  t: TTranslator
): string | null {
  // A card that just started waiting for approval takes priority.
  const announcedPending = new Set(previous.flatMap((turn) => turn.pendingActionIds));
  const newPending = next.flatMap((turn) => turn.pendingActionIds).filter((id) => !announcedPending.has(id));
  if (newPending.length > 0) {
    const waiting = next.reduce((count, turn) => count + turn.pendingActionIds.length, 0);
    return t("copilot.live_region.approvals_waiting", { count: waiting });
  }

  // A turn that was streaming and just finished (or failed) is announced once.
  const previousById = new Map(previous.map((turn) => [turn.id, turn]));
  for (const turn of next) {
    if (turn.role !== "assistant") continue;
    const before = previousById.get(turn.id);
    if (before?.state !== "streaming") continue;
    if (turn.state === "complete") return t("copilot.live_region.answered");
    if (turn.state === "error") return t("copilot.live_region.could_not_respond");
  }
  return null;
}

/**
 * A visually-hidden polite live region that announces finished answers and
 * approval requests, never a streaming token. The transcript is streamed in
 * place (the same turn object mutates), so this holds the previous snapshot in
 * a ref and re-diffs on every render, announcing only real transitions.
 */
export function CopilotLiveRegion(props: { turns: TCopilotTurn[] }) {
  const { turns } = props;
  const { t } = useTranslation();
  const previousRef = useRef<TCopilotTurnSnapshot[] | null>(null);
  const [announcement, setAnnouncement] = useState<{ id: number; text: string }>({ id: 0, text: "" });

  // No dependency array: runs after every render so in-place turn mutations are
  // still compared. Only a real transition reaches ``setAnnouncement``, so there
  // is no update loop. Mirrors the panel's dependency-free scroll-follow effect.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => {
    const current = snapshotTurns(turns);
    const previous = previousRef.current;
    if (previous === null) {
      previousRef.current = current;
      return;
    }
    previousRef.current = current;
    const text = copilotAnnouncement(previous, current, t);
    if (text) setAnnouncement((previousState) => ({ id: previousState.id + 1, text }));
  });

  // The keyed inner node re-mounts on every announcement, so identical text
  // (two finished answers in a row) is announced again rather than swallowed.
  return (
    <span aria-live="polite" role="status" className="sr-only" data-testid="copilot-live-region">
      <span key={announcement.id}>{announcement.text}</span>
    </span>
  );
}
