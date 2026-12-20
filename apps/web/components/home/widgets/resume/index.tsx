/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useRef } from "react";
import { observer } from "mobx-react";
import useSWR from "swr";
import { useTranslation } from "@plane/i18n";
import type { THomeWidgetProps, TResumeEntityData } from "@plane/types";
// plane ui
import { EmptyStateCompact } from "@plane/blocks/empty-state";
// services
import { WorkspaceService } from "@/services/workspace.service";
import { EWidgetKeys, WidgetLoader } from "../loaders";
import { ResumeIssue } from "./issue";
import { ResumeModule } from "./module";
import { ResumeCycle } from "./cycle";

const WIDGET_KEY = EWidgetKeys.RESUME;
const workspaceService = new WorkspaceService();

function resolveResume(
  activity: TResumeEntityData,
  ref: React.RefObject<HTMLDivElement | null>,
  workspaceSlug: string
) {
  switch (activity.entity_name) {
    case "issue":
      return <ResumeIssue activity={activity} ref={ref} workspaceSlug={workspaceSlug} />;
    case "module":
      return <ResumeModule activity={activity} ref={ref} workspaceSlug={workspaceSlug} />;
    case "cycle":
      return <ResumeCycle activity={activity} ref={ref} workspaceSlug={workspaceSlug} />;
    default:
      return <></>;
  }
}

export const ResumeWidget = observer(function ResumeWidget(props: THomeWidgetProps) {
  const { workspaceSlug } = props;
  const { t } = useTranslation();
  // ref
  const ref = useRef<HTMLDivElement>(null);

  const { data: resumeItems, isLoading } = useSWR(
    workspaceSlug ? `WORKSPACE_RESUME_${workspaceSlug}` : null,
    workspaceSlug ? () => workspaceService.fetchWorkspaceResume(workspaceSlug.toString()) : null,
    {
      revalidateIfStale: false,
      revalidateOnFocus: false,
      revalidateOnReconnect: false,
    }
  );

  if (!isLoading && resumeItems?.length === 0)
    return (
      <div ref={ref} className="max-h-[500px] overflow-y-auto">
        <div className="mb-3 flex items-center justify-between">
          <div className="text-body-sm-semibold text-tertiary">{t("home.resume.title")}</div>
        </div>
        <div className="flex w-full items-center justify-center rounded-lg border border-subtle-1 bg-surface-1 py-10">
          <EmptyStateCompact assetKey="widget" assetClassName="size-20" title={t("home.resume.empty")} />
        </div>
      </div>
    );

  return (
    <div className="-mx-2">
      <div className="mb-3 flex items-center justify-between px-2">
        <div className="text-body-sm-semibold text-tertiary">{t("home.resume.title")}</div>
      </div>
      <div className="vertical-scrollbar scrollbar-sm flex max-h-[228px] flex-col overflow-y-auto">
        {isLoading && <WidgetLoader widgetKey={WIDGET_KEY} />}
        {!isLoading &&
          resumeItems
            ?.filter((item) => item.entity_data)
            .map((item) => <div key={item.id}>{resolveResume(item, ref, workspaceSlug.toString())}</div>)}
      </div>
    </div>
  );
});
