/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

/**
 * Slash-command registry for the Copilot composer.
 *
 * A command is a ``/word`` typed into the chat input that expands into a ready
 * prompt template; the copilot's screen context still travels alongside every
 * message, so a template can say "the current screen" and resolve to whatever
 * the user is looking at. The list is a plain array so adding a command is a
 * one-entry change.
 */

export type TCopilotCommand = {
  /** Stable id, used as the i18n key segment root and for tests. */
  id: string;
  /** The trigger word, without the leading slash, e.g. "summarize". */
  trigger: string;
  /** i18n key for the picker's description of the command. */
  descriptionKey: string;
  /** i18n key for the prompt template the command expands into. */
  templateKey: string;
};

export const COPILOT_COMMANDS: readonly TCopilotCommand[] = [
  {
    id: "summarize",
    trigger: "summarize",
    descriptionKey: "copilot.composer.commands.summarize.description",
    templateKey: "copilot.composer.commands.summarize.template",
  },
  {
    id: "create",
    trigger: "create",
    descriptionKey: "copilot.composer.commands.create.description",
    templateKey: "copilot.composer.commands.create.template",
  },
  {
    id: "standup",
    trigger: "standup",
    descriptionKey: "copilot.composer.commands.standup.description",
    templateKey: "copilot.composer.commands.standup.template",
  },
  {
    id: "triage",
    trigger: "triage",
    descriptionKey: "copilot.composer.commands.triage.description",
    templateKey: "copilot.composer.commands.triage.template",
  },
  {
    id: "report",
    trigger: "report",
    descriptionKey: "copilot.composer.commands.report.description",
    templateKey: "copilot.composer.commands.report.template",
  },
  {
    id: "find",
    trigger: "find",
    descriptionKey: "copilot.composer.commands.find.description",
    templateKey: "copilot.composer.commands.find.template",
  },
  {
    id: "remember",
    trigger: "remember",
    descriptionKey: "copilot.composer.commands.remember.description",
    templateKey: "copilot.composer.commands.remember.template",
  },
];

/** The translation function the copilot components pass around. */
export type TComposerTranslator = (key: string, params?: Record<string, unknown>) => string;

/**
 * The command whose trigger starts with ``query`` (case-insensitive), or
 * ``undefined`` when nothing matches. A blank query returns nothing, so a bare
 * ``/`` does not commit to a command.
 */
export function findCommand(query: string): TCopilotCommand | undefined {
  const q = query.trim().toLowerCase();
  if (!q) return undefined;
  return COPILOT_COMMANDS.find((command) => command.trigger.startsWith(q));
}

/**
 * Expand a chosen command into the prompt text to write back into the input.
 * ``translate`` resolves the template i18n key; tests pass an identity or the
 * English-locale translator.
 */
export function expandCommand(translate: TComposerTranslator, command: TCopilotCommand): string {
  return translate(command.templateKey);
}
