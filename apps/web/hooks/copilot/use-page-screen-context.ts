/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

// hooks
import { useMember } from "@/hooks/store/use-member";
// store
import type { TCopilotContextInput } from "@/store/copilot-context.store";
// utils
import { descriptionOutline } from "@/utils/copilot-description-outline";

type TPageLike = {
  id?: string;
  name?: string;
  access?: unknown;
  is_locked?: boolean;
  owned_by?: string;
  updated_at?: string | Date | null;
  description_html?: string | null;
  project_ids?: string[];
};

/**
 * The Copilot context item for an open page, deeper than the old name-only
 * summary: owner, access, whether it is locked, when it changed, and an outline
 * of its headings with sizes.
 */
export const usePageScreenContext = (page: TPageLike | null | undefined): TCopilotContextInput | null => {
  const { getUserDetails } = useMember();

  if (!page || !page.id) return null;

  return {
    type: "page",
    id: page.id,
    title: page.name ?? page.id,
    name: page.name ?? page.id,
    project_ids: page.project_ids,
    owner: page.owned_by ? (getUserDetails(page.owned_by)?.display_name ?? null) : null,
    access: page.access ?? null,
    locked: page.is_locked ?? false,
    updated_at: page.updated_at ?? null,
    outline: descriptionOutline(page.description_html),
  };
};
