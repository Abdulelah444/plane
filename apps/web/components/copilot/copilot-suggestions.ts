/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { TCopilotContextPayload } from "@/store/copilot-context.store";

/**
 * Suggested prompts for the copilot's empty state. Contextual where the open
 * entity is known (work item / page / module), so a blank chat hints at a
 * specific ask; otherwise a short, capability-surfacing fallback so the wide
 * write-tool catalogue is discoverable from a fresh conversation.
 */

/** The ``title`` of the most specific context entry of a given type. */
function entityName(payload: TCopilotContextPayload | undefined, type: string): string | undefined {
  const entry = payload?.screen.find((item) => item.type === type);
  const title = entry?.title;
  return title && title.trim().length > 0 ? title.trim() : undefined;
}

/** 3–4 example prompts the user can tap to pre-fill the input. */
export function copilotSuggestions(payload: TCopilotContextPayload | undefined): string[] {
  const workItem = entityName(payload, "work_item");
  if (workItem) {
    return [
      `Summarize "${workItem}" and suggest next steps`,
      `Draft sub-tasks for "${workItem}"`,
      `Write a status update for "${workItem}"`,
      `What could be blocking "${workItem}"?`,
    ];
  }

  const page = entityName(payload, "page");
  if (page) {
    return [
      `Summarize "${page}"`,
      `Turn "${page}" into a list of work items`,
      `Suggest improvements to "${page}"`,
      `Draft a follow-up page from "${page}"`,
    ];
  }

  const module = entityName(payload, "module");
  if (module) {
    return [
      `Summarize the "${module}" module`,
      `Suggest work items for the "${module}" module`,
      `What's overdue in the "${module}" module?`,
      `Write a progress update for the "${module}" module`,
    ];
  }

  const project = entityName(payload, "project");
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
