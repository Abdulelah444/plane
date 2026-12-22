/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
import { Link } from "react-router";
// plane imports
import { cn } from "@plane/utils";
// hooks
import { useProject } from "@/hooks/store/use-project";
import { useRouterParams } from "@/hooks/store/use-router-params";
// components
import { resultKeyValues } from "./copilot-answer";
import {
  chipHref,
  readResultEntities,
  resolveProjectId,
  summarizeActionResult,
  writeResultEntities,
} from "./copilot-result-utils";
// The readable value view, from the answer components module.
import { CopilotKeyValueView } from "./copilot-answer-view";

function useResolvedProjectId(projectRef?: string): string | undefined {
  const projectStore = useProject();
  const { projectId: routeProjectId } = useRouterParams();
  return resolveProjectId(projectRef, routeProjectId, projectStore.getProjectById, projectStore.getProjectByIdentifier);
}

function Chip(props: { href?: string; label: string }) {
  const className = cn(
    "inline-flex items-center rounded-full border border-subtle bg-layer-2 px-2 py-0.5 text-caption-sm-medium text-accent-primary",
    props.href && "hover:bg-layer-1"
  );
  if (!props.href) return <span className={className}>{props.label}</span>;
  return (
    <Link to={props.href} className={className}>
      {props.label}
    </Link>
  );
}

/** The project ref a tool call carried (UUID or identifier), when present. */
function projectRefOf(args?: Record<string, unknown>): string | undefined {
  return typeof args?.project_id === "string" ? args.project_id : undefined;
}

/**
 * The result of a settled (approved) write action: a short per-tool summary and
 * entity chips deep-linking to the work item / module / page / view. Raw JSON is
 * kept only for result shapes this component does not know.
 */
export const CopilotActionResultView = observer(function CopilotActionResultView(props: {
  workspaceSlug: string;
  tool: string;
  result: Record<string, unknown>;
  arguments?: Record<string, unknown>;
}) {
  const { workspaceSlug, tool, result, arguments: args } = props;
  const projectId = useResolvedProjectId(projectRefOf(args));
  const entities = writeResultEntities(tool, result);
  const summary = summarizeActionResult(tool, result);
  const unknownShape = !summary && entities.length === 0;

  return (
    <div className="mt-2 flex flex-col gap-1.5">
      {summary && <p className="text-caption-sm-regular text-secondary">{summary}</p>}
      {entities.length > 0 && (
        <ul className="flex flex-wrap gap-1">
          {entities.map((entity) => (
            <li key={`${entity.kind}-${entity.id}`}>
              <Chip href={chipHref(workspaceSlug, projectId, entity)} label={entity.label} />
            </li>
          ))}
        </ul>
      )}
      {/* An unrecognised shape is read field by field, never as raw JSON. */}
      {unknownShape && <CopilotKeyValueView rows={resultKeyValues(result)} />}
    </div>
  );
});

/** Entity chips for a read-tool result (the work items the model looked up). */
export const CopilotReadResultChips = observer(function CopilotReadResultChips(props: {
  workspaceSlug: string;
  tool: string;
  result: Record<string, unknown>;
  arguments: Record<string, unknown>;
}) {
  const { workspaceSlug, tool, result, arguments: args } = props;
  const projectId = useResolvedProjectId(projectRefOf(args));
  const entities = readResultEntities(tool, result);
  if (entities.length === 0) return null;
  return (
    <span className="ml-1 inline-flex flex-wrap items-center gap-1">
      {entities.map((entity) => (
        <Chip
          key={`${entity.kind}-${entity.id}`}
          href={chipHref(workspaceSlug, projectId, entity)}
          label={entity.label}
        />
      ))}
    </span>
  );
});
