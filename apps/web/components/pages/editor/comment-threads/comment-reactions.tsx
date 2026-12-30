/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useMemo, useState } from "react";
import { stringToEmoji } from "@plane/blocks/emoji-icon-picker";
import { EmojiReactionButton, EmojiReactionGroup, EmojiReactionPicker } from "@plane/blocks/emoji-reaction";
import type { EmojiReactionType } from "@plane/blocks/emoji-reaction";
import type { TPageComment, TPageCommentReaction } from "@plane/types";

type TProps = {
  comment: TPageComment;
  currentUserId: string | undefined;
  disabled?: boolean;
  /** Toggle the current user's reaction (`reaction` is the emoji's code string). */
  onReact: (commentId: string, reaction: string) => Promise<void> | void;
};

const NO_REACTIONS: TPageCommentReaction[] = [];

/**
 * The emoji reactions on one page comment, grouped by emoji, plus the picker
 * to add another. A click on an existing reaction toggles the current user's
 * own reaction on or off (`reacted` shows which ones are theirs).
 */
export function PageCommentReactions(props: TProps) {
  const { comment, currentUserId, disabled = false, onReact } = props;
  const [isPickerOpen, setIsPickerOpen] = useState(false);

  const reactions = comment.reactions ?? NO_REACTIONS;

  const userReactions = useMemo(
    () => new Set(reactions.filter((entry) => entry.actor === currentUserId).map((entry) => entry.reaction)),
    [reactions, currentUserId]
  );

  const groups: EmojiReactionType[] = useMemo(() => {
    const byReaction = new Map<string, TPageCommentReaction[]>();
    for (const entry of reactions) {
      byReaction.set(entry.reaction, [...(byReaction.get(entry.reaction) ?? []), entry]);
    }
    return Array.from(byReaction.entries()).map(([reaction, entries]) => ({
      emoji: stringToEmoji(reaction),
      count: entries.length,
      reacted: userReactions.has(reaction),
      users: entries
        .map((entry) => entry.display_name ?? entry.actor_detail?.display_name ?? "")
        .filter((name): name is string => Boolean(name)),
    }));
  }, [reactions, userReactions]);

  const handleReactionClick = (emoji: string) => {
    if (disabled) return;
    // Convert emoji back to the code point string the API stores.
    const reaction = Array.from(emoji)
      .map((char) => char.codePointAt(0))
      .join("-");
    void onReact(comment.id, reaction);
  };

  const handleEmojiSelect = (reaction: string) => {
    if (disabled) return;
    // The picker already emits the emoji's code point string.
    void onReact(comment.id, reaction);
  };

  if (disabled && groups.length === 0) return null;

  return (
    <div className="mt-1" data-testid="page-comment-reactions" data-comment-id={comment.id}>
      <EmojiReactionGroup
        disabled={disabled}
        reactions={groups}
        onReactionClick={handleReactionClick}
        showAddButton={!disabled}
        addReactionButton={
          <EmojiReactionPicker
            isOpen={isPickerOpen}
            handleToggle={setIsPickerOpen}
            onChange={handleEmojiSelect}
            disabled={disabled}
            render={<EmojiReactionButton />}
            placement="bottom-start"
          />
        }
      />
    </div>
  );
}
