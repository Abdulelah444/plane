/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { AiStar1Outline } from "@makeplane/propel/icons";
import { useTranslation } from "@plane/i18n";
// hooks
import { useCopilot } from "@/hooks/store/use-copilot";
import { useCopilotContextStore } from "@/hooks/store/use-copilot-context";
// local imports
import { useCopilotInlineEnabled, useCopilotSurface } from "../copilot/use-copilot-inline";

type Props = {
  /** The comments in the thread, in order, as "author: text" lines. */
  lines: string[];
  /** What the thread is about, e.g. `OWNIT-12`, shown to the model as the subject. */
  subject: string;
  /** A stable id for the thread, used as the context layer's identity. */
  threadId?: string;
};

const MAX_THREAD_CHARS = 6000;

/**
 * "Summarise thread" and "Draft reply" on a comment thread (work-item comments
 * and anchored threads).
 *
 * Both open the copilot with the thread already in context: the thread travels
 * as a `comment_thread` screen layer carrying its text (capped), and the prompt
 * names the subject so the model knows which conversation it is looking at. The
 * person then edits or sends from the panel; nothing is posted on their behalf.
 *
 * Renders nothing when the inline entry points are switched off.
 */
export function CommentThreadCopilotActions(props: Props) {
  const { lines, subject, threadId } = props;
  const { focus } = useCopilot();
  const contextStore = useCopilotContextStore();
  const { t } = useTranslation();
  // The comment actions are both an entry point and "help with comments".
  const enabled = useCopilotInlineEnabled() && useCopilotSurface("comments");

  if (!enabled || lines.length === 0) return null;

  const run = (prompt: string) => {
    // Hand the thread to the copilot as the most-specific layer, so "this
    // thread" means this one even when several are open.
    contextStore.register({
      type: "comment_thread",
      id: threadId ?? `thread:${subject}`,
      title: subject,
      messages: lines.length,
      thread: lines.join("\n").slice(0, MAX_THREAD_CHARS),
    });
    focus(prompt);
  };

  return (
    <div className="flex flex-wrap items-center gap-2" data-testid="comment-thread-copilot-actions">
      <button
        type="button"
        onClick={() => run(t("copilot.ask.about_comment_thread"))}
        className="inline-flex items-center gap-1 rounded-sm px-2 py-1 text-body-xs-medium text-tertiary hover:bg-surface-2 hover:text-primary"
        data-testid="comment-thread-summarize"
      >
        <AiStar1Outline className="size-3.5" />
        {t("copilot.ask.summarise_thread")}
      </button>
      <button
        type="button"
        onClick={() => run(t("copilot.ask.draft_reply"))}
        className="inline-flex items-center gap-1 rounded-sm px-2 py-1 text-body-xs-medium text-tertiary hover:bg-surface-2 hover:text-primary"
        data-testid="comment-thread-draft-reply"
      >
        <AiStar1Outline className="size-3.5" />
        {t("copilot.ask.draft_reply_action")}
      </button>
    </div>
  );
}
