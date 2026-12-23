/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useMemo } from "react";
// plane imports
import type { TDescriptionVersionDetails, TDescriptionVersionsListResponse } from "@plane/types";
// services
import { WorkItemVersionService } from "@/services/issue";

// one service for every work item detail; it takes its project from each call
const workItemVersionService = new WorkItemVersionService();

export type TDescriptionVersionOperations = {
  /** The work item's saved description versions, newest first. */
  fetchDescriptionVersions: (
    workspaceSlug: string,
    projectId: string,
    issueId: string
  ) => Promise<TDescriptionVersionsListResponse>;
  retrieveDescriptionVersion: (
    workspaceSlug: string,
    projectId: string,
    issueId: string,
    versionId: string
  ) => Promise<TDescriptionVersionDetails>;
};

/**
 * The reads behind the description version history. They hang off `TIssueOperations`' users rather than the
 * page-level object so the detail page, the peek overview and anything else that draws a description share
 * one shape.
 */
export const useDescriptionVersionOperations = (): TDescriptionVersionOperations =>
  useMemo(
    () => ({
      fetchDescriptionVersions: (workspaceSlug, projectId, issueId) =>
        workItemVersionService.listDescriptionVersions(workspaceSlug, projectId, issueId),
      retrieveDescriptionVersion: (workspaceSlug, projectId, issueId, versionId) =>
        workItemVersionService.retrieveDescriptionVersion(workspaceSlug, projectId, issueId, versionId),
    }),
    []
  );
