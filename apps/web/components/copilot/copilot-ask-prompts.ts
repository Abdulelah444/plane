/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

// The translation function the copilot components pass around (from ``useTranslation``).
type TTranslator = (key: string, params?: Record<string, unknown>) => string;

/** The shape of the translator, exported so the inline-edit hook can pass ``t`` through. */
export type TCopilotAskPrompt = TTranslator;

/**
 * The one-shot prompts the inline "Ask copilot about this" entry points pre-fill
 * into the panel input. One per surface type, so an ask reads as if written for
 * the screen it came from ("Summarize the OWNIT-12 cycle"), not as a generic
 * question the person has to rewrite first.
 *
 * ``inlineTask`` is the one exception: a background AI draft ("Run in
 * background" in the review dialog) asks for an *edit* of the text in context,
 * so its prompt says which edit and where it goes rather than what the screen
 * is. ``surface`` names the writing surface itself ("the page body"), alongside
 * the entity the person is on.
 */
export function copilotAskPrompt(
  t: TTranslator,
  label: string,
  contextType?: string,
  inlineTask?: string,
  surface?: string
): string {
  if (inlineTask) {
    const key = inlineTask === "custom" ? "copilot.ask.inline_draft" : `copilot.ask.inline_${inlineTask}`;
    const specific = t(key, { target: label, surface: surface ?? label });
    // An unknown task (a newer surface than this build) still gets a usable ask.
    return specific && !specific.startsWith("copilot.ask.")
      ? specific
      : t("copilot.ask.inline_draft", { target: label });
  }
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
