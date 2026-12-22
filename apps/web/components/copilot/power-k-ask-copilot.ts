/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { AiStar1Outline } from "@makeplane/propel/icons";
// components
import type { TPowerKCommandConfig, TPowerKContextType } from "@/components/power-k/core/types";
// hooks
import { useCopilot } from "@/hooks/store/use-copilot";
// local imports
import {
  useCopilotAskPrompt,
  useCopilotInlineEnabled,
  useCopilotInlineTarget,
  type TCopilotTarget,
} from "./use-copilot-inline";

type Props = {
  /** The Power-K context the command belongs to ("work-item", "page", …). */
  contextType: TPowerKContextType;
  /** The entity the palette is open on, so the command names it even when the
   * screen's top context layer is something broader (a list behind a peek). */
  name: string;
  /** The short label the prompt uses, e.g. the identifier. Defaults to `name`. */
  label?: string;
};

/**
 * The Power-K "Ask copilot about this" command. It asks about whatever the
 * palette is open on — the work item, page, cycle or module — with the same
 * screen context the panel would send, and it is absent (not just disabled) when
 * the inline entry points are switched off.
 *
 * Returns a one-element array to spread straight into a command list.
 */
export function usePowerKAskCopilotCommand(props: Props): TPowerKCommandConfig[] {
  const { contextType, name, label } = props;
  const { focus } = useCopilot();
  const screenAsk = useCopilotAskPrompt();
  const enabled = useCopilotInlineEnabled();
  const target = useCopilotInlineTarget();

  if (!enabled) return [];

  const entityName = (label ?? target?.label ?? name).trim();
  if (!entityName) return [];
  // The live target (when the palette is on this entity) names the prompt by its
  // type; a passed-in label is the identifier the screen knowns it by.
  const askTarget: TCopilotTarget =
    target && target.label === entityName ? target : { label: entityName, title: entityName, type: contextType };
  return [
    {
      id: "ask_copilot_about_this",
      i18n_title: "power_k.contextual_actions.ask_copilot",
      icon: AiStar1Outline,
      group: "contextual",
      contextType,
      type: "action",
      action: () => focus(screenAsk(askTarget)),
      modifierShortcut: "cmd+shift+a",
      isEnabled: () => true,
      isVisible: () => true,
      closeOnSelect: true,
    },
  ];
}
