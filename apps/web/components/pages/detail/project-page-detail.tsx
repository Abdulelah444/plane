/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import { observer } from "mobx-react";
import Link from "next/link";
import useSWR from "swr";
// plane types
import { Button } from "@makeplane/propel/elements/button";
import { UnlinkOutline } from "@makeplane/propel/icons";
import type { TSearchEntityRequestPayload, TWebhookConnectionQueryParams } from "@plane/types";
import { EFileAssetType } from "@plane/types";
// plane ui
import { useTranslation } from "@plane/i18n";
import type { TContextMenuItem } from "@plane/blocks/context-menu";
import { ConfirmDialog } from "@plane/blocks/dialog";
// plane utils
// components
import { LogoSpinner } from "@/components/common/logo-spinner";
import { IssuePeekOverview } from "@/components/issues/peek-overview";
import type { TPageRootConfig, TPageRootHandlers } from "@/components/pages/editor/page-root";
import { PageCommentThreadsProvider } from "@/components/pages/editor/comment-threads/provider";
import { PageWithComments } from "@/components/pages/editor/comment-threads/page-with-comments";
import type { TModulePageContext } from "@/components/pages/module-page-context";
import { PageHeaderActions } from "@/components/pages/header/actions";
import { PageSyncingBadge } from "@/components/pages/header/syncing-badge";
// hooks
import { useEditorConfig } from "@/hooks/editor";
import { useEditorAsset } from "@/hooks/store/use-editor-asset";
import { useWorkspace } from "@/hooks/store/use-workspace";
import { useAppRouter } from "@/hooks/use-app-router";
// plane web hooks
import { EPageStoreType, usePage, usePageStore } from "@/hooks/store";
import { useCopilotContext } from "@/hooks/store/use-copilot-context";
import { useModule } from "@/hooks/store/use-module";
import { useModulePageUnlink } from "@/hooks/use-module-page-unlink";
import { usePageScreenContext } from "@/hooks/copilot/use-page-screen-context";
// plane web services
import { WorkspaceService } from "@/services/workspace.service";
// services
import { ProjectPageService, ProjectPageVersionService } from "@/services/page";
// store
import { PageCommentProvider, PageCommentStore } from "@/store/page-comments";

const workspaceService = new WorkspaceService();
const projectPageService = new ProjectPageService();
const projectPageVersionService = new ProjectPageVersionService();

const storeType = EPageStoreType.PROJECT;

export type TProjectPageDetailProps = {
  workspaceSlug: string;
  projectId: string;
  pageId: string;
  /** True when the route header is not present (e.g. the module Page tab). */
  embedded?: boolean;
  /** Called instead of redirecting to the pages list when the page is deleted. */
  onDeleted?: () => void;
  /** Present when the page is embedded in a module's Page tab. */
  moduleContext?: TModulePageContext;
};

export const ProjectPageDetail = observer(function ProjectPageDetail(props: TProjectPageDetailProps) {
  const { workspaceSlug, projectId, pageId, embedded = false, onDeleted, moduleContext } = props;
  // translation
  const { t } = useTranslation();
  // router
  const router = useAppRouter();
  // store hooks
  const { createPage, fetchPageDetails } = usePageStore(storeType);
  const page = usePage({
    pageId,
    storeType,
  });
  // One comment store per page instance: the comments belong to the page that
  // is mounted, not to the route forever.
  const [pageCommentStore] = useState(() => new PageCommentStore());
  const { getWorkspaceBySlug } = useWorkspace();
  const { uploadEditorAsset, duplicateEditorAsset } = useEditorAsset();
  // derived values
  const workspaceId = workspaceSlug ? (getWorkspaceBySlug(workspaceSlug)?.id ?? "") : "";
  const { canCurrentUserAccessPage, id, updateDescription } = page ?? {};
  // register the open page as a copilot screen-context layer (only when the
  // signed-in user can access it — nothing beyond that ever reaches the model).
  const pageContext = usePageScreenContext(page && id && canCurrentUserAccessPage ? page : null);
  useCopilotContext(pageContext);
  // entity search handler
  const fetchEntityCallback = useCallback(
    async (payload: TSearchEntityRequestPayload) =>
      await workspaceService.searchEntity(workspaceSlug, {
        ...payload,
        project_id: projectId,
      }),
    [projectId, workspaceSlug]
  );
  // editor config
  const { getEditorFileHandlers } = useEditorConfig();
  // fetch page details
  const { error: pageDetailsError } = useSWR(
    `PAGE_DETAILS_${pageId}`,
    () => fetchPageDetails(workspaceSlug, projectId, pageId),
    {
      revalidateIfStale: true,
      revalidateOnFocus: true,
      revalidateOnReconnect: true,
    }
  );
  // page root handlers
  const pageRootHandlers: TPageRootHandlers = useMemo(
    () => ({
      create: createPage,
      fetchAllVersions: async (pageIdArg) =>
        await projectPageVersionService.fetchAllVersions(workspaceSlug, projectId, pageIdArg),
      fetchDescriptionBinary: async () => {
        if (!id) return;
        return await projectPageService.fetchDescriptionBinary(workspaceSlug, projectId, id);
      },
      fetchEntity: fetchEntityCallback,
      fetchVersionDetails: async (pageIdArg, versionId) =>
        await projectPageVersionService.fetchVersionById(workspaceSlug, projectId, pageIdArg, versionId),
      restoreVersion: async (pageIdArg, versionId) =>
        await projectPageVersionService.restoreVersion(workspaceSlug, projectId, pageIdArg, versionId),
      getRedirectionLink: (pageIdArg) => {
        if (pageIdArg) {
          return `/${workspaceSlug}/projects/${projectId}/pages/${pageIdArg}`;
        } else {
          return `/${workspaceSlug}/projects/${projectId}/pages`;
        }
      },
      updateDescription: updateDescription ?? (async () => {}),
    }),
    [createPage, fetchEntityCallback, id, updateDescription, workspaceSlug, projectId]
  );
  // page root config
  const pageRootConfig: TPageRootConfig = useMemo(
    () => ({
      fileHandler: getEditorFileHandlers({
        projectId,
        uploadFile: async (blockId, file) => {
          const { asset_id } = await uploadEditorAsset({
            blockId,
            data: {
              entity_identifier: id ?? "",
              entity_type: EFileAssetType.PAGE_DESCRIPTION,
            },
            file,
            projectId,
            workspaceSlug,
          });
          return asset_id;
        },
        duplicateFile: async (assetId: string) => {
          const { asset_id } = await duplicateEditorAsset({
            assetId,
            entityId: id,
            entityType: EFileAssetType.PAGE_DESCRIPTION,
            projectId,
            workspaceSlug,
          });
          return asset_id;
        },
        workspaceId,
        workspaceSlug,
      }),
    }),
    [getEditorFileHandlers, projectId, workspaceId, workspaceSlug, uploadEditorAsset, id, duplicateEditorAsset]
  );

  const webhookConnectionParams: TWebhookConnectionQueryParams = useMemo(
    () => ({
      documentType: "project_page",
      projectId,
      workspaceSlug,
    }),
    [projectId, workspaceSlug]
  );

  // module-context: an "Unlink from this module" row in the page's "..." menu.
  const [unlinkOpen, setUnlinkOpen] = useState(false);
  const { isUnlinking, performUnlink } = useModulePageUnlink({ moduleContext, pageId });
  const { getModuleById } = useModule();
  const moduleDetails = moduleContext && getModuleById(moduleContext.moduleId);
  const canUnlink = !!moduleContext && !!moduleDetails?.page_id;

  const headerExtraOptions: TContextMenuItem[] | undefined = useMemo(() => {
    if (!canUnlink) return undefined;
    return [
      {
        key: "unlink-module",
        title: t("module.page.actions.unlink"),
        icon: UnlinkOutline,
        action: () => setUnlinkOpen(true),
      },
    ];
  }, [canUnlink, t]);

  useEffect(() => {
    if (page?.deleted_at && page?.id) {
      if (embedded) {
        onDeleted?.();
      } else {
        router.push(pageRootHandlers.getRedirectionLink());
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [page?.deleted_at, page?.id]);

  if ((!page || !id) && !pageDetailsError)
    return (
      <div className="grid size-full place-items-center">
        <LogoSpinner />
      </div>
    );

  if (pageDetailsError || !canCurrentUserAccessPage)
    return (
      <div className="flex h-full w-full flex-col items-center justify-center">
        <h3 className="text-center text-body-md-semibold">{t("page_not_found.title")}</h3>
        <p className="mt-3 text-center text-body-xs-regular text-secondary">{t("page_not_found.description")}</p>
        <Button
          variant="secondary"
          size="sm"
          stretch="auto"
          render={<Link href={`/${workspaceSlug}/projects/${projectId}/pages`} className="mt-5" />}
        >
          {t("page_not_found.cta")}
        </Button>
      </div>
    );

  if (!page) return null;

  return (
    <div className="flex h-full flex-col justify-between">
      <div className="relative flex h-full w-full flex-shrink-0 flex-col overflow-hidden">
        {embedded && (
          <>
            {canUnlink && (
              <ConfirmDialog
                isOpen={unlinkOpen}
                handleClose={() => !isUnlinking && setUnlinkOpen(false)}
                handleSubmit={async () => {
                  await performUnlink();
                  setUnlinkOpen(false);
                }}
                title={t("module.page.actions.unlink_confirm_title")}
                content={t("module.page.actions.unlink_confirm_description")}
                primaryButtonText={{
                  default: t("module.page.actions.unlink_confirm"),
                  loading: t("module.page.actions.unlinking"),
                }}
                secondaryButtonText={t("common.cancel")}
                isSubmitting={isUnlinking}
                variant="warning"
              />
            )}
            <div className="flex items-center justify-end gap-2 border-b border-subtle px-4 py-2">
              <PageSyncingBadge syncStatus={page.isSyncingWithServer} />
              <PageHeaderActions
                page={page}
                storeType={storeType}
                extraOptions={headerExtraOptions}
                moduleContext={moduleContext}
              />
            </div>
          </>
        )}
        <PageCommentProvider value={pageCommentStore}>
          <PageCommentThreadsProvider
            workspaceSlug={workspaceSlug}
            projectId={projectId}
            pageId={pageId}
            enabled={!!page?.canCurrentUserAccessPage}
          >
            <PageWithComments
              config={pageRootConfig}
              handlers={pageRootHandlers}
              storeType={storeType}
              page={page}
              webhookConnectionParams={webhookConnectionParams}
              workspaceSlug={workspaceSlug}
              projectId={projectId}
            />
          </PageCommentThreadsProvider>
        </PageCommentProvider>
        <IssuePeekOverview />
      </div>
    </div>
  );
});
