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
import { useCopilotInlineEnabled } from "./use-copilot-inline";

type Props = {
  /** A ready-made prompt pre-filled into the panel input. */
  suggestedPrompt?: string;
  /** Accessibility label; defaults to "Ask copilot about this". */
  ariaLabel?: string;
  /** Whether to show the label as a tooltip on hover/focus. */
  showTooltip?: boolean;
  /** Optional size override for the host header. */
  size?: "sm" | "md" | "lg" | "xs";
  /** Button variant, so a header can match its neighbouring controls. */
  variant?: "ghost" | "secondary" | "tertiary";
};

/**
 * An "Ask copilot about this" entry point for entity headers. Opens the copilot
 * and pre-fills a suggested prompt; the entity itself is registered by its screen
 * through ``useCopilotContext``, so the button carries only the prompt.
 *
 * Returns nothing when the person (or a workspace admin) switched the inline
 * entry points off: one switch turns every one of these buttons off at once.
 */
export const AskCopilotButton = (props: Props) => {
  const {
    suggestedPrompt,
    ariaLabel = "Ask copilot about this",
    showTooltip = true,
    size = "md",
    variant = "ghost",
  } = props;
  const { focus } = useCopilot();
  const enabled = useCopilotInlineEnabled();

  if (!enabled) return null;

  return (
    <IconButton
      type="button"
      variant={variant}
      size={size}
      aria-label={ariaLabel}
      showTooltip={showTooltip}
      onClick={() => focus(suggestedPrompt)}
      icon={<Icon icon={AiStar1Outline} />}
    />
  );
};
