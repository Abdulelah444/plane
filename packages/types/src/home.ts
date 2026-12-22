/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { TLogoProps } from "./common";
import type { TIssuePriorities } from "./issues";
import type { TModuleStatus } from "./module/modules";

export type TRecentActivityFilterKeys = "all item" | "issue" | "page" | "project" | "workspace_page";
export type THomeWidgetKeys =
  | "quick_links"
  | "recents"
  | "my_stickies"
  | "overview_stats"
  | "assigned_issues"
  | "created_issues"
  | "issues_by_state_groups"
  | "issues_by_priority"
  | "ai_summary"
  | "quick_tutorial"
  | "new_at_plane"
  | "new_in_project"
  | "pinned_items"
  | "resume"
  | "notifications"
  | "agent_suggestions";

export type THomeWidgetProps = {
  workspaceSlug: string;
};

export type TPageEntityData = {
  id: string;
  name: string;
  logo_props: TLogoProps;
  project_id?: string;
  owned_by: string;
  project_identifier?: string;
};

export type TProjectEntityData = {
  id: string;
  name: string;
  logo_props: TLogoProps;
  project_members: string[];
  identifier: string;
};

export type TIssueEntityData = {
  id: string;
  name: string;
  state: string;
  priority: TIssuePriorities;
  assignees: string[];
  type: string | null;
  sequence_id: number;
  project_id: string;
  project_identifier: string;
  is_epic: boolean;
};

export type TActivityEntityData = {
  id: string;
  entity_name: "page" | "project" | "issue" | "workspace_page";
  entity_identifier: string;
  visited_at: string;
  entity_data: TPageEntityData | TProjectEntityData | TIssueEntityData;
};

export type TResumeEntityName = "issue" | "module" | "cycle";

export type TModuleEntityData = {
  id: string;
  name: string;
  logo_props: TLogoProps;
  project_id: string;
  project_identifier: string;
  status: TModuleStatus;
};

export type TCycleEntityData = {
  id: string;
  name: string;
  logo_props: TLogoProps;
  project_id: string;
  project_identifier: string;
  start_date: string | null;
  end_date: string | null;
};

export type TResumeEntityData = {
  id: string;
  entity_name: TResumeEntityName;
  entity_identifier: string;
  visited_at: string;
  entity_data: TIssueEntityData | TModuleEntityData | TCycleEntityData | null;
};

export type TLinkEditableFields = {
  title: string;
  url: string;
};

export type TLink = TLinkEditableFields & {
  created_by_id: string;
  id: string;
  metadata: any;
  workspace_slug: string;

  //need
  created_at: Date;
};

export type TLinkMap = {
  [workspace_slug: string]: TLink;
};

export type TLinkIdMap = {
  [workspace_slug: string]: string[];
};

export type TWidgetEntityData = {
  key: THomeWidgetKeys;
  name: string;
  is_enabled: boolean;
  sort_order: number;
};

export type TPinnedItemEntityType = "vault_document" | "module" | "issue";

export type TPinnedItemFilterKey = "all" | TPinnedItemEntityType;

export type TPinnedItemEntityData = {
  id: string;
  title: string;
  project_id: string | null;
  project_identifier: string;
  project_name: string;
  sequence_id?: number | null;
};

export type TPinnedItem = {
  id: string;
  entity_type: TPinnedItemEntityType;
  entity_identifier: string;
  project_id: string;
  created_at: string;
  entity_data: TPinnedItemEntityData | null;
};

export type TPinnedItemTogglePayload = {
  entity_type: TPinnedItemEntityType;
  entity_identifier: string;
  project_id: string;
};

export type TPinnedItemToggleResponse = {
  is_pinned: boolean;
  item: TPinnedItem | null;
};

export type TAISummaryResponse = {
  summary: string;
};

export type TProjectActivityEntityType = "module" | "page" | "vault" | "issue";

export type TProjectActivityActor = {
  id: string;
  display_name: string;
  avatar_url: string | null;
};

export type TProjectActivityEvent = {
  id: string;
  type: string;
  entity_type: TProjectActivityEntityType;
  entity_id: string | null;
  actor: TProjectActivityActor | null;
  occurred_at: string;
  summary: string;
  title: string;
  identifier: string | null;
  project_id: string;
  project_identifier: string;
  sequence_id: number | null;
};
