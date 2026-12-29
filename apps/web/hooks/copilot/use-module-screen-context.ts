/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { IModule } from "@plane/types";
// hooks
import { useMember } from "@/hooks/store/use-member";
// store
import type { TCopilotContextInput } from "@/store/copilot-context.store";
// utils
import { descriptionOutline } from "@/utils/copilot-description-outline";

export type TModuleScreenTab = "work_items" | "page";

/**
 * The Copilot context item for an open module, deeper than the old name/status:
 * lead, members, dates, a description outline, its links, whether it has a
 * workspace page, which tab is open and its progress (items per state group and
 * a done percentage). Its items are carried by the list layer, so this stays
 * summary-only.
 */
export const useModuleScreenContext = (
  module: IModule | null | undefined,
  tab: TModuleScreenTab = "work_items"
): TCopilotContextInput | null => {
  const { getUserDetails } = useMember();

  if (!module) return null;

  const lead = module.lead_id ? (getUserDetails(module.lead_id)?.display_name ?? null) : null;
  const members = (module.member_ids ?? []).map((memberId) => getUserDetails(memberId)?.display_name ?? memberId);
  const total = module.total_issues ?? 0;
  const completed = module.completed_issues ?? 0;
  const donePercent = total > 0 ? Math.round((completed / total) * 100) : 0;

  return {
    type: "module",
    id: module.id,
    title: module.name,
    name: module.name,
    status: module.status ?? null,
    lead,
    members,
    start_date: module.start_date ?? null,
    target_date: module.target_date ?? null,
    description_outline: descriptionOutline(module.description_html),
    links: (module.link_module ?? []).slice(0, 5).map((link) => ({ title: link.title, url: link.url })),
    has_page: Boolean(module.page_id),
    page_id: module.page_id ?? null,
    tab,
    progress: {
      total,
      completed,
      done_percent: donePercent,
      backlog: module.backlog_issues ?? 0,
      started: module.started_issues ?? 0,
      unstarted: module.unstarted_issues ?? 0,
      cancelled: module.cancelled_issues ?? 0,
    },
    total_issues: total,
  };
};
