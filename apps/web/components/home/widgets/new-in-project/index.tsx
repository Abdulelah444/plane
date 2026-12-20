/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import Link from "next/link";
import { observer } from "mobx-react";
import useSWR from "swr";
import { useTranslation } from "@plane/i18n";
// plane ui
import { Avatar } from "@makeplane/propel/components/avatar";
import { Menu, MenuContent, MenuItem, MenuTrigger } from "@makeplane/propel/components/menu";
import { Pill } from "@makeplane/propel/components/pill";
import {
  ChevronDownOutline,
  FolderOutline,
  ModuleOutline,
  PagesOutline,
  WorkItemsOutline,
} from "@makeplane/propel/icons";
import { EmptyStateCompact } from "@plane/blocks/empty-state";
// plane types
import type { THomeWidgetProps, TProjectActivityEntityType, TProjectActivityEvent } from "@plane/types";
// plane utils
import { calculateTimeAgo, generateWorkItemLink, getFileURL } from "@plane/utils";
// services
import { ProjectService } from "@/services/project";
// hooks
import { useProject } from "@/hooks/store/use-project";

const projectService = new ProjectService();

type TActivityFilterKeys = "all" | TProjectActivityEntityType;

const FILTERS: { key: TActivityFilterKeys; i18n_key: string }[] = [
  { key: "all", i18n_key: "home.new_in_project.filters.all" },
  { key: "module", i18n_key: "home.new_in_project.filters.module" },
  { key: "page", i18n_key: "home.new_in_project.filters.page" },
  { key: "vault", i18n_key: "home.new_in_project.filters.vault" },
  { key: "issue", i18n_key: "home.new_in_project.filters.issue" },
];

const SKELETON_ROWS = [0, 1, 2, 3];

const ENTITY_ICONS: Record<TProjectActivityEntityType, React.ReactNode> = {
  module: <ModuleOutline className="size-4" />,
  page: <PagesOutline className="size-4" />,
  vault: <FolderOutline className="size-4" />,
  issue: <WorkItemsOutline className="size-4" />,
};

function resolveLink(event: TProjectActivityEvent, workspaceSlug: string): string | null {
  const base = `/${workspaceSlug}/projects/${event.project_id}`;
  switch (event.entity_type) {
    case "module":
      return event.entity_id ? `${base}/modules/${event.entity_id}` : null;
    case "page":
      return event.entity_id ? `${base}/pages/${event.entity_id}` : null;
    case "vault":
      return `${base}/vault`;
    case "issue":
      return generateWorkItemLink({
        workspaceSlug,
        projectId: event.project_id,
        issueId: event.entity_id,
        projectIdentifier: event.project_identifier,
        sequenceId: event.sequence_id,
      });
    default:
      return null;
  }
}

export const NewInProjectWidget = observer(function NewInProjectWidget(props: THomeWidgetProps) {
  const { workspaceSlug } = props;
  const { t } = useTranslation();
  const { joinedProjectIds, getProjectById } = useProject();

  // states
  const [projectId, setProjectId] = useState<string | undefined>(undefined);
  const [filter, setFilter] = useState<TActivityFilterKeys>("all");

  // derived values
  const projects = joinedProjectIds.map((id) => getProjectById(id)).filter((project) => project !== undefined);
  const selectedProjectId = projectId ?? projects[0]?.id;
  const selectedProject = projects.find((project) => project.id === selectedProjectId);

  const { data: events, isLoading } = useSWR(
    selectedProjectId ? `PROJECT_ACTIVITY_${workspaceSlug}_${selectedProjectId}_${filter}` : null,
    selectedProjectId
      ? () =>
          projectService.fetchProjectActivity(
            workspaceSlug.toString(),
            selectedProjectId,
            filter === "all" ? undefined : filter
          )
      : null,
    {
      revalidateIfStale: false,
      revalidateOnFocus: false,
      revalidateOnReconnect: false,
    }
  );

  if (projects.length === 0) return null;

  return (
    <div>
      <div className="mb-3 flex items-center justify-between gap-2">
        <div className="text-body-sm-semibold text-tertiary">{t("home.new_in_project.title")}</div>
        <div className="flex items-center gap-2">
          {selectedProject && (
            <Menu>
              <MenuTrigger
                render={
                  <Pill
                    size="sm"
                    variant="outline"
                    render={<button type="button" className="!text-body-xs-medium" />}
                    label={`${selectedProject.identifier} · ${selectedProject.name}`}
                    endIcon={<ChevronDownOutline className="size-3.5" />}
                  />
                }
              />
              <MenuContent side="bottom" align="end">
                {projects.map((project) => (
                  <MenuItem key={project.id} label={project.name} onClick={() => setProjectId(project.id)} />
                ))}
              </MenuContent>
            </Menu>
          )}
          <Menu>
            <MenuTrigger
              render={
                <Pill
                  size="sm"
                  variant="outline"
                  render={<button type="button" className="!text-body-xs-medium" />}
                  label={t(FILTERS.find((item) => item.key === filter)?.i18n_key ?? "")}
                  endIcon={<ChevronDownOutline className="size-3.5" />}
                />
              }
            />
            <MenuContent side="bottom" align="end">
              {FILTERS.map((item) => (
                <MenuItem key={item.key} label={t(item.i18n_key)} onClick={() => setFilter(item.key)} />
              ))}
            </MenuContent>
          </Menu>
        </div>
      </div>

      {isLoading ? (
        <div className="flex flex-col gap-2 rounded-lg border border-subtle-1 bg-surface-1 p-3">
          {SKELETON_ROWS.map((row) => (
            <div key={row} className="flex items-center gap-2">
              <div className="size-5 flex-shrink-0 animate-pulse rounded bg-layer-2" />
              <div className="flex-1 space-y-1.5">
                <div className="h-3 w-2/3 animate-pulse rounded bg-layer-2" />
                <div className="h-2.5 w-1/2 animate-pulse rounded bg-layer-2" />
              </div>
            </div>
          ))}
        </div>
      ) : !events || events.length === 0 ? (
        <div className="flex w-full items-center justify-center rounded-lg border border-subtle-1 bg-surface-1 py-10">
          <EmptyStateCompact assetKey="widget" assetClassName="size-20" title={t("home.new_in_project.empty")} />
        </div>
      ) : (
        <div className="vertical-scrollbar scrollbar-sm flex max-h-[360px] flex-col overflow-y-auto">
          {events
            .filter((event) => event.entity_id)
            .map((event) => {
              const link = resolveLink(event, workspaceSlug.toString());
              const actor = event.actor;
              return (
                <Link
                  key={event.id}
                  href={link ?? "#"}
                  className="flex items-center gap-2 rounded-md px-2 py-2 hover:bg-layer-1"
                >
                  <span className="grid size-5 flex-shrink-0 place-items-center text-tertiary">
                    {ENTITY_ICONS[event.entity_type]}
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5">
                      {event.identifier && (
                        <span className="text-caption-md-regular whitespace-nowrap text-tertiary">
                          {event.identifier}
                        </span>
                      )}
                      <span className="truncate text-body-sm-medium text-primary">{event.title}</span>
                    </div>
                    <div className="flex items-center gap-1.5 truncate text-caption-md-regular text-tertiary">
                      {actor && (
                        <Avatar
                          alt={actor.display_name}
                          fallback={actor.display_name?.[0]?.toUpperCase()}
                          src={getFileURL(actor.avatar_url ?? "")}
                          size="xs"
                        />
                      )}
                      <span className="truncate">
                        {actor ? `${actor.display_name} ${event.summary}` : event.summary}
                      </span>
                    </div>
                  </div>
                  <span className="flex-shrink-0 text-caption-md-regular text-tertiary">
                    {calculateTimeAgo(event.occurred_at)}
                  </span>
                </Link>
              );
            })}
        </div>
      )}
    </div>
  );
});
