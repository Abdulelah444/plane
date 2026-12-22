/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useState } from "react";
import { VaultService } from "@plane/services";
import type { TSearchEntityRequestPayload } from "@plane/types";

// hooks
import { useCopilotContextStore } from "@/hooks/store/use-copilot-context";
import { useProjectView } from "@/hooks/store/use-project-view";
import useDebounce from "@/hooks/use-debounce";
// services
import { WorkspaceService } from "@/services/workspace.service";
// local
import { mentionKey, mentionsFromSearchResponse, uniqueMentions, type TCopilotMention } from "./mentions";

const workspaceService = new WorkspaceService();
const vaultService = new VaultService();

/** The entity-search types the composer's picker covers in one request. */
const SEARCH_TYPES: TSearchEntityRequestPayload["query_type"] = [
  "issue",
  "project",
  "cycle",
  "module",
  "page",
  "user_mention",
];

/**
 * Fetches mention candidates for the composer picker.
 *
 * A single debounced ``entity-search`` call covers work items, pages, modules,
 * cycles, projects and people; the current project's views and vault files are
 * folded in from their stores so every mention kind is reachable. The result is
 * deduplicated and returned unordered — the picker groups and orders it.
 */
export function useCopilotMentions(workspaceSlug: string, query: string): TCopilotMention[] {
  const [mentions, setMentions] = useState<TCopilotMention[]>([]);
  const debouncedQuery = useDebounce(query, 150);

  const projectView = useProjectView();
  const contextStore = useCopilotContextStore();

  // The current project id, from the screen-context project layer when present.
  const projectId = contextStore.payload.screen.find((item) => item.type === "project")?.id ?? undefined;

  useEffect(() => {
    let cancelled = false;
    if (debouncedQuery.trim() === "") {
      setMentions([]);
      return () => {
        cancelled = true;
      };
    }

    // Views: read already-loaded views for the current project, filtered client-side.
    const views: TCopilotMention[] = (projectId ? (projectView.getProjectViews(projectId) ?? []) : [])
      .filter((view) => view.name.toLowerCase().includes(debouncedQuery.toLowerCase()))
      .map((view) => ({
        kind: "view",
        id: view.id,
        title: view.name,
        summary: { project_id: view.project },
      }));

    void workspaceService
      .searchEntity(workspaceSlug, {
        count: 20,
        query_type: SEARCH_TYPES,
        query: debouncedQuery,
        ...(projectId ? { project_id: projectId } : {}),
      })
      .then((response) => {
        if (cancelled) return undefined;
        const searched = mentionsFromSearchResponse(response);
        setMentions(uniqueMentions([...searched, ...views]));
        return undefined;
      })
      .catch(() => {
        if (!cancelled) setMentions(views);
        return undefined;
      });

    // Vault files for the current project, folded in when one is open.
    if (projectId) {
      void vaultService
        .listFiles(workspaceSlug, projectId)
        .then((files) => {
          if (cancelled) return undefined;
          const q = debouncedQuery.toLowerCase();
          const vault: TCopilotMention[] = files
            .filter((file) => file.name.toLowerCase().includes(q))
            .map((file) => ({
              kind: "vault_file",
              id: file.id,
              title: file.name,
              summary: { project_id: projectId, path: file.name },
            }));
          setMentions((current) => uniqueMentions([...current, ...vault]));
          return undefined;
        })
        .catch(() => undefined);
    }

    return () => {
      cancelled = true;
    };
  }, [debouncedQuery, workspaceSlug, projectId, projectView]);

  // Deduplicate one more time so a re-render never shows duplicates.
  return mentions.filter(
    (mention, index, all) => all.findIndex((candidate) => mentionKey(candidate) === mentionKey(mention)) === index
  );
}
