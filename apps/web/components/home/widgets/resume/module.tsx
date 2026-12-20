/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useRouter } from "next/navigation";
import { observer } from "mobx-react";
// plane types
import { ModuleStatusIcon } from "@plane/blocks/icons";
import type { TModuleEntityData, TResumeEntityData } from "@plane/types";
import { calculateTimeAgo } from "@plane/utils";
// components
import { ListItem } from "@/components/core/list";

type Props = {
  activity: TResumeEntityData;
  ref: React.RefObject<HTMLDivElement | null>;
  workspaceSlug: string;
};

export const ResumeModule = observer(function ResumeModule({ activity, ref, workspaceSlug }: Props) {
  // router
  const router = useRouter();
  // derived values
  const moduleDetails = activity.entity_data as TModuleEntityData;

  if (!moduleDetails) return <></>;

  const moduleLink = `/${workspaceSlug}/projects/${moduleDetails.project_id}/modules/${moduleDetails.id}`;

  return (
    <ListItem
      key={activity.id}
      itemLink={moduleLink}
      title={moduleDetails.name}
      prependTitleElement={
        <div className="flex flex-shrink-0 items-center gap-2">
          <ModuleStatusIcon status={moduleDetails.status} height="16px" width="16px" />
          <div className="text-caption-md-regular whitespace-nowrap text-tertiary">
            {moduleDetails.project_identifier}
          </div>
        </div>
      }
      appendTitleElement={
        <div className="flex-shrink-0 text-caption-md-regular text-tertiary">
          {calculateTimeAgo(activity.visited_at)}
        </div>
      }
      parentRef={ref}
      disableLink={false}
      className="!min-h-[38px] !flex-row !gap-0 rounded-md border-none !px-2 !py-2"
      itemClassName="!gap-2"
      linkClassName="!gap-2"
      titleClassName="text-body-sm-medium"
      leftElementClassName="!gap-2"
      onItemClick={(e) => {
        e.preventDefault();
        e.stopPropagation();
        router.push(moduleLink);
      }}
    />
  );
});
