/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { AiStar1Outline } from "@makeplane/propel/icons";
import { IconButton } from "@makeplane/propel/components/icon-button";
import { Icon } from "@makeplane/propel/components/icon";
// hooks
import { useCopilot } from "@/hooks/store/use-copilot";

type Props = {
  /** The entity the copilot is asked about (work item / page / module). */
  context: Record<string, unknown>;
  /** A ready-made prompt pre-filled into the panel input. */
  suggestedPrompt?: string;
  /** Accessibility label; defaults to "Ask copilot about this". */
  ariaLabel?: string;
  /** Whether to show the label as a tooltip on hover/focus. */
  showTooltip?: boolean;
  /** Optional size override for the host header. */
  size?: "sm" | "md" | "lg" | "xs";
};

/**
 * An "Ask copilot about this" entry point for entity headers. Opens the copilot
 * focused on the given entity and pre-fills a suggested prompt, so the user can
 * ask about the thing on screen without restating what it is.
 */
export const AskCopilotButton = (props: Props) => {
  const { context, suggestedPrompt, ariaLabel = "Ask copilot about this", showTooltip = true, size = "md" } = props;
  const { focusEntity } = useCopilot();

  return (
    <IconButton
      type="button"
      variant="ghost"
      size={size}
      aria-label={ariaLabel}
      showTooltip={showTooltip}
      onClick={() => focusEntity(context, suggestedPrompt)}
      icon={<Icon icon={AiStar1Outline} />}
    />
  );
};
