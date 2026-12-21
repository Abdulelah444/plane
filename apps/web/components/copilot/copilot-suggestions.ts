/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { TCopilotContextPayload } from "@/store/copilot-context.store";

/** The translation function the copilot components pass around (from ``useTranslation``). */
type TTranslator = (key: string, params?: Record<string, unknown>) => string;

/**
 * Suggested prompts for the copilot's empty state. Contextual where the open
 * entity is known (work item / page / module / view / list), so a blank chat
 * hints at a specific ask; otherwise a short, capability-surfacing fallback so
 * the wide write-tool catalogue is discoverable from a fresh conversation.
 */

/** The ``title`` of the most specific context entry of a given type. */
function entityName(payload: TCopilotContextPayload | undefined, type: string): string | undefined {
  const entry = payload?.screen.find((item) => item.type === type);
  const title = entry?.title;
  return title && title.trim().length > 0 ? title.trim() : undefined;
}

function listLayout(payload: TCopilotContextPayload | undefined): string | undefined {
  const entry = payload?.screen.find((item) => item.type === "list");
  if (!entry) return undefined;
  const layout = entry.summary?.layout;
  return typeof layout === "string" ? layout : undefined;
}

/** 3–5 example prompts the user can tap to pre-fill the input. */
export function copilotSuggestions(t: TTranslator, payload: TCopilotContextPayload | undefined): string[] {
  const workItem = entityName(payload, "work_item");
  if (workItem) {
    return [
      t("copilot.suggestions.work_item_summarize", { name: workItem }),
      t("copilot.suggestions.work_item_draft_subtasks", { name: workItem }),
      t("copilot.suggestions.work_item_status_update", { name: workItem }),
      t("copilot.suggestions.work_item_blocking", { name: workItem }),
    ];
  }

  const page = entityName(payload, "page");
  if (page) {
    return [
      t("copilot.suggestions.page_summarize", { name: page }),
      t("copilot.suggestions.page_turn_into_items", { name: page }),
      t("copilot.suggestions.page_improvements", { name: page }),
      t("copilot.suggestions.page_follow_up", { name: page }),
    ];
  }

  const module = entityName(payload, "module");
  if (module) {
    return [
      t("copilot.suggestions.module_summarize", { name: module }),
      t("copilot.suggestions.module_progress", { name: module }),
      t("copilot.suggestions.module_overdue", { name: module }),
      t("copilot.suggestions.module_suggest_items", { name: module }),
    ];
  }

  const view = entityName(payload, "view");
  if (view) {
    return [
      t("copilot.suggestions.view_filtering", { name: view }),
      t("copilot.suggestions.view_how_many", { name: view }),
      t("copilot.suggestions.view_summarize", { name: view }),
      t("copilot.suggestions.view_list_all", { name: view }),
    ];
  }

  const layout = listLayout(payload);
  if (layout) {
    if (layout === "kanban" || layout === "board") {
      return [
        t("copilot.suggestions.board_overdue"),
        t("copilot.suggestions.board_groups"),
        t("copilot.suggestions.board_summarize"),
        t("copilot.suggestions.list_all"),
      ];
    }
    return [
      t("copilot.suggestions.list_how_many"),
      t("copilot.suggestions.list_overdue"),
      t("copilot.suggestions.list_summarize"),
      t("copilot.suggestions.list_all"),
    ];
  }

  const project = entityName(payload, "project");
  if (project) {
    return [
      t("copilot.suggestions.project_open", { name: project }),
      t("copilot.suggestions.project_summarize", { name: project }),
      t("copilot.suggestions.notes_to_items"),
      t("copilot.suggestions.project_capabilities", { name: project }),
    ];
  }

  return [
    t("copilot.suggestions.fallback_open"),
    t("copilot.suggestions.fallback_summarize"),
    t("copilot.suggestions.notes_to_items"),
    t("copilot.suggestions.fallback_capabilities"),
  ];
}
