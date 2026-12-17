/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { ReactNode } from "react";
// plane imports
import type { TCommentAnchorTarget } from "@plane/types";
import { cn } from "@plane/utils";

/** The short, human label for a structural anchor target: "R3", "T2", "R3 · Refused when". */
export function formatCommentTarget(target: TCommentAnchorTarget): string {
  switch (target.kind) {
    case "card":
      return target.id;
    case "row":
      return target.id;
    case "field":
      return `${target.id} · ${target.fieldKey}`;
  }
}

type TQuoteChipProps = {
  /** The quoted text. */
  text: string;
  /** Optional click handler (used to jump to the highlight from a comment). */
  onClick?: () => void;
  /** Optional trailing control, e.g. a dismiss button in the composer. */
  trailing?: ReactNode;
  /** The stable card/row/field id the quote points at; shown as a leading badge. */
  target?: TCommentAnchorTarget;
  /** Optional leading icon. */
  leading?: ReactNode;
  className?: string;
};

/**
 * A compact chip that shows the text a comment is anchored to. Rendered above the
 * composer while writing, and inside a posted comment's card. Clicking the chip
 * in a posted comment jumps back to its highlight in the description.
 */
export function QuoteChip(props: TQuoteChipProps) {
  const { text, onClick, trailing, leading, target, className } = props;
  const normalized = text.replace(/\s+/g, " ").trim();
  const isInteractive = Boolean(onClick);

  const content = (
    <>
      {leading && <span className="shrink-0 text-tertiary">{leading}</span>}
      {target && (
        <span
          className="font-mono shrink-0 rounded-sm bg-accent-subtle px-1.5 py-0.5 text-caption-sm-regular text-accent-primary"
          data-testid="comment-quote-target-id"
        >
          {formatCommentTarget(target)}
        </span>
      )}
      <span className="min-w-0 truncate text-body-sm-regular text-secondary">{normalized}</span>
      {trailing && <span className="shrink-0">{trailing}</span>}
    </>
  );

  const baseClassName = cn(
    "flex max-w-full items-center gap-2 rounded-md border border-subtle bg-surface-2 px-3 py-1.5 text-left",
    isInteractive && "cursor-pointer hover:border-strong hover:bg-surface-1",
    className
  );

  if (isInteractive) {
    return (
      <button type="button" className={baseClassName} onClick={onClick} data-testid="comment-quote-chip">
        {content}
      </button>
    );
  }

  return (
    <div className={baseClassName} data-testid="comment-quote-chip">
      {content}
    </div>
  );
}
