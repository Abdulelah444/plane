/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

/*
 * The prompts the selection dropdown sends for the two kinds that reach the
 * Copilot. They live apart from the hook so the wording is testable on its own and
 * one place owns it: "Check" must report and change nothing, "Do" must propose and
 * wait for approval.
 */

/** The prompt a "Check" suggestion sends: compare, report, change nothing. */
export const checkPrompt = (question: string): string =>
  `${question} Compare the selected text with the rest of this document and report what does not match: names, numbers, refusals, casing, structure. List each mismatch with the place it appears in. Do not change anything.`;

/** The prompt a "Do" suggestion sends: propose the action, change nothing until approved. */
export const proposePrompt = (question: string): string =>
  `${question} Propose this as a change I can approve. Show exactly what it will create or edit before anything is applied, and change nothing until I approve it.`;
