/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

/**
 * Suggested prompts for the copilot's empty state. Contextual where the open
 * entity is known (work item / page / module), so a blank chat hints at a
 * specific ask; otherwise a short, capability-surfacing fallback so the wide
 * write-tool catalogue is discoverable from a fresh conversation.
 */

/** The ``name`` field of a context entry, when the entry is a named object. */
function entityName(context: Record<string, unknown> | undefined, key: string): string | undefined {
  const value = context?.[key];
  if (!value || typeof value !== "object") return undefined;
  const name = (value as Record<string, unknown>).name;
  return typeof name === "string" && name.trim().length > 0 ? name.trim() : undefined;
}

/** 3–4 example prompts the user can tap to pre-fill the input. */
export function copilotSuggestions(context: Record<string, unknown> | undefined): string[] {
  const workItem = entityName(context, "work_item");
  if (workItem) {
    return [
      `Summarize "${workItem}" and suggest next steps`,
      `Draft sub-tasks for "${workItem}"`,
      `Write a status update for "${workItem}"`,
      `What could be blocking "${workItem}"?`,
    ];
  }

  const page = entityName(context, "page");
  if (page) {
    return [
      `Summarize "${page}"`,
      `Turn "${page}" into a list of work items`,
      `Suggest improvements to "${page}"`,
      `Draft a follow-up page from "${page}"`,
    ];
  }

  const module = entityName(context, "module");
  if (module) {
    return [
      `Summarize the "${module}" module`,
      `Suggest work items for the "${module}" module`,
      `What's overdue in the "${module}" module?`,
      `Write a progress update for the "${module}" module`,
    ];
  }

  const project = entityName(context, "project");
  if (project) {
    return [
      `What's open in ${project}?`,
      `Summarize ${project}`,
      `Turn my notes into work items`,
      `What can you do for ${project}?`,
    ];
  }

  return [
    "What's open in this project?",
    "Summarize this project",
    "Turn my notes into work items",
    "What can you do?",
  ];
}
