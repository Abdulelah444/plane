/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useRef } from "react";
import { observer } from "mobx-react";
import { Checkbox } from "@makeplane/propel/components/checkbox";
import { cn } from "@plane/utils";
// hooks
import { useCopilotSelectionStore } from "@/hooks/store/use-copilot-selection";

type Props = {
  issueId: string;
  /** The parent hover group classes that reveal the checkbox on hover. */
  hoverClass?: string;
};

/**
 * The Copilot's lightweight row/card selector: a hover-revealed checkbox,
 * shift-click selects a range, and a long-press on a coarse (touch) pointer
 * adds the row. Independent of bulk selection on purpose — its only effect is
 * the Copilot's "these".
 */
export const CopilotRowSelect = observer(function CopilotRowSelect(props: Props) {
  const { issueId, hoverClass } = props;
  const selection = useCopilotSelectionStore();
  const isSelected = selection.isSelected(issueId);
  const longPressTimer = useRef<number | null>(null);
  const suppressNextClick = useRef(false);

  const startLongPress = () => {
    if (typeof window === "undefined") return;
    if (!window.matchMedia?.("(pointer: coarse)")?.matches) return;
    suppressNextClick.current = false;
    longPressTimer.current = window.setTimeout(() => {
      suppressNextClick.current = true;
      selection.select(issueId);
    }, 450);
  };

  const cancelLongPress = () => {
    if (longPressTimer.current !== null) {
      window.clearTimeout(longPressTimer.current);
      longPressTimer.current = null;
    }
  };

  return (
    <span
      className={cn(
        "pointer-events-none inline-flex opacity-0 transition-opacity",
        hoverClass,
        isSelected && "pointer-events-auto opacity-100"
      )}
      data-selection-issue-id={issueId}
      onPointerDown={startLongPress}
      onPointerUp={cancelLongPress}
      onPointerLeave={cancelLongPress}
      onPointerCancel={cancelLongPress}
    >
      <Checkbox
        checked={isSelected}
        aria-label="Select work item for the copilot"
        onClick={(e) => {
          e.stopPropagation();
          if (suppressNextClick.current) {
            suppressNextClick.current = false;
            return;
          }
          selection.toggle(issueId, e.shiftKey);
        }}
      />
    </span>
  );
});
