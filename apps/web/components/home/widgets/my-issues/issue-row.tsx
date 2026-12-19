/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useRef } from "react";
import { observer } from "mobx-react";
// plane types
import { PriorityIcon, StateGroupIcon } from "@plane/blocks/icons";
import { Icon } from "@makeplane/propel/components/icon";
import { WorkItemsOutline } from "@makeplane/propel/icons";
import { Tooltip } from "@makeplane/propel/components/tooltip";
import type { TIssue } from "@plane/types";
// plane utils
import { generateWorkItemLink } from "@plane/utils";
// components
import { ListItem } from "@/components/core/list";
import { ButtonAvatars } from "@/components/dropdowns/member/avatar";
// hooks
import { useProject } from "@/hooks/store/use-project";
import { useProjectState } from "@/hooks/store/use-project-state";

type Props = {
  issue: TIssue;
  workspaceSlug: string;
};

export const MyIssuesRow = observer(function MyIssuesRow(props: Props) {
  const { issue, workspaceSlug } = props;
  // ref
  const ref = useRef<HTMLDivElement>(null);
  // hooks
  const { getStateById } = useProjectState();
  const { getProjectIdentifierById } = useProject();
  // derived values
  const projectIdentifier = getProjectIdentifierById(issue?.project_id);
  const state = getStateById(issue?.state_id);

  const workItemLink = generateWorkItemLink({
    workspaceSlug,
    projectId: issue?.project_id,
    issueId: issue?.id,
    projectIdentifier,
    sequenceId: issue?.sequence_id,
  });

  return (
    <ListItem
      key={issue.id}
      id={`issue-${issue.id}`}
      itemLink={workItemLink}
      title={issue.name}
      prependTitleElement={
        <div className="flex flex-shrink-0 items-center gap-2">
          <div className="flex items-center justify-center gap-1.5">
            <div className="grid size-4 flex-shrink-0 place-items-center">
              <WorkItemsOutline className="size-4 text-tertiary" />
            </div>
            <div className="text-caption-md-regular whitespace-nowrap text-tertiary">
              {projectIdentifier}-{issue?.sequence_id}
            </div>
          </div>
        </div>
      }
      quickActionElement={
        <div className="flex items-center gap-2">
          <Tooltip label={state?.name ?? "State"}>
            <Icon
              size="md"
              icon={
                <StateGroupIcon stateGroup={state?.group ?? "backlog"} color={state?.color} percentage={state?.order} />
              }
            />
          </Tooltip>
          <Tooltip label={issue?.priority ?? "Priority"}>
            <Icon size="md" icon={<PriorityIcon priority={issue?.priority} />} />
          </Tooltip>
          {issue?.assignee_ids?.length > 0 && (
            <ButtonAvatars showTooltip={false} userIds={issue.assignee_ids} size="xs" max={3} />
          )}
        </div>
      }
      disableLink={false}
      parentRef={ref}
      className="!min-h-[38px] !flex-row !gap-0 rounded-md border-none !px-2 !py-2"
      itemClassName="!gap-2"
      linkClassName="!gap-2"
      titleClassName="text-body-sm-medium"
      leftElementClassName="!gap-2"
      preventDefaultProgress
    />
  );
});
