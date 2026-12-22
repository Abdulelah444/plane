/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

// The translation function the copilot components pass around (from ``useTranslation``).
type TTranslator = (key: string, params?: Record<string, unknown>) => string;

/**
 * The one-shot prompts the inline "Ask copilot about this" entry points pre-fill
 * into the panel input. One per surface type, so an ask reads as if written for
 * the screen it came from ("Summarize the OWNIT-12 cycle"), not as a generic
 * question the person has to rewrite first.
 */
export function copilotAskPrompt(t: TTranslator, label: string, contextType?: string): string {
  switch (contextType) {
    case "work_item":
      return t("copilot.ask.about_work_item", { label });
    case "page":
      return t("copilot.ask.about_page", { label });
    case "module":
      return t("copilot.ask.about_module", { label });
    case "cycle":
      return t("copilot.ask.about_cycle", { label });
    case "view":
      return t("copilot.ask.about_view", { label });
    case "analytics":
      return t("copilot.ask.about_analytics", { label });
    case "intake_item":
      return t("copilot.ask.about_intake");
    default:
      return t("copilot.ask.about", { label });
  }
}
