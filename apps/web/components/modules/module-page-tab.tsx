/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import { observer } from "mobx-react";
import useSWR from "swr";
// plane imports
import { EUserPermissions, EUserPermissionsLevel } from "@plane/constants";
import { useTranslation } from "@plane/i18n";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogHeading,
  DialogMain,
  DialogTitle,
} from "@makeplane/propel/components/dialog";
import { Input } from "@makeplane/propel/components/input";
import { DocumentationOutline } from "@makeplane/propel/icons";
import { TemplateService } from "@plane/services";
import type { TProjectTemplate } from "@plane/types";
import { getPageName } from "@plane/utils";
import { EmptyStateDetailed } from "@plane/blocks/empty-state";
import { setToast } from "@plane/blocks/toast";
// components
import { LogoSpinner } from "@/components/common/logo-spinner";
import { ProjectPageDetail } from "@/components/pages/detail/project-page-detail";
// hooks
import { EPageStoreType, usePage } from "@/hooks/store";
import { useModule } from "@/hooks/store/use-module";
import { useUserPermissions } from "@/hooks/store/user";
// services
import { ProjectPageService } from "@/services/page";

const templateService = new TemplateService();
const projectPageService = new ProjectPageService();

const storeType = EPageStoreType.PROJECT;

type Props = {
  workspaceSlug: string;
  projectId: string;
  moduleId: string;
};

/** The error message from a failed API call, or the generic fallback. */
const errorMessage = (error: unknown, fallback: string): string => {
  if (error && typeof error === "object" && "error" in error && typeof error.error === "string") return error.error;
  return fallback;
};

type TTemplateDialogProps = {
  isOpen: boolean;
  workspaceSlug: string;
  projectId: string;
  isSubmitting: boolean;
  onClose: () => void;
  onPick: (template: TProjectTemplate) => void;
};

/** Lists the project's page templates; the default one is marked. */
function ModulePageTemplateDialog(props: TTemplateDialogProps) {
  const { isOpen, workspaceSlug, projectId, isSubmitting, onClose, onPick } = props;
  // plane hooks
  const { t } = useTranslation();
  const { data, isLoading } = useSWR(isOpen ? `PROJECT_PAGE_TEMPLATES_${workspaceSlug}_${projectId}` : null, () =>
    templateService.list(workspaceSlug, projectId, "page")
  );
  const templates = data ?? [];

  return (
    <Dialog
      open={isOpen}
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <DialogContent size="md">
        <DialogMain>
          <DialogHeader>
            <DialogHeading>
              <DialogTitle>{t("module.page.empty.templates_title")}</DialogTitle>
            </DialogHeading>
          </DialogHeader>
          <div className="flex max-h-80 flex-col gap-1 overflow-y-auto px-4 pb-4">
            {isLoading ? (
              <div className="grid place-items-center py-6">
                <LogoSpinner />
              </div>
            ) : templates.length === 0 ? (
              <p className="py-6 text-center text-body-sm-regular text-tertiary">
                {t("module.page.empty.no_templates")}
              </p>
            ) : (
              templates.map((template) => (
                <button
                  key={template.id}
                  type="button"
                  disabled={isSubmitting}
                  className="flex items-start gap-2.5 rounded-md px-2 py-2 text-left hover:bg-layer-1 disabled:opacity-60"
                  onClick={() => onPick(template)}
                >
                  <DocumentationOutline className="mt-0.5 size-4 shrink-0 text-accent-primary" />
                  <span className="flex min-w-0 flex-col gap-0.5">
                    <span className="truncate text-body-sm-medium text-primary">
                      {template.name}
                      {template.is_default && (
                        <span className="ml-2 text-caption-sm-regular text-tertiary">
                          {t("module.page.empty.default")}
                        </span>
                      )}
                    </span>
                    <span className="truncate text-caption-sm-regular text-tertiary">
                      {template.sections.map((section) => section.heading).join(" · ") ||
                        t("module.page.empty.no_sections")}
                    </span>
                  </span>
                </button>
              ))
            )}
          </div>
        </DialogMain>
      </DialogContent>
    </Dialog>
  );
}

type TLinkPageDialogProps = {
  isOpen: boolean;
  workspaceSlug: string;
  projectId: string;
  isSubmitting: boolean;
  onClose: () => void;
  onPick: (pageId: string) => void;
};

/** Pick an existing project page to link to the module. */
function ModulePageLinkDialog(props: TLinkPageDialogProps) {
  const { isOpen, workspaceSlug, projectId, isSubmitting, onClose, onPick } = props;
  // states
  const [query, setQuery] = useState("");
  // plane hooks
  const { t } = useTranslation();
  const { data, isLoading } = useSWR(isOpen ? `PROJECT_PAGES_FOR_MODULE_${workspaceSlug}_${projectId}` : null, () =>
    projectPageService.fetchAll(workspaceSlug, projectId)
  );
  // derived values
  const pages = data ?? [];
  const search = query.trim().toLowerCase();
  const filteredPages = pages.filter(
    (page) => !page.archived_at && !page.deleted_at && (page.name ?? "").toLowerCase().includes(search)
  );

  return (
    <Dialog
      open={isOpen}
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <DialogContent size="md">
        <DialogMain>
          <DialogHeader>
            <DialogHeading>
              <DialogTitle>{t("module.page.link_dialog.title")}</DialogTitle>
            </DialogHeading>
          </DialogHeader>
          <div className="flex flex-col gap-2 px-4 pb-4">
            <Input
              size="md"
              type="text"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder={t("module.page.link_dialog.search_placeholder")}
              aria-label={t("module.page.link_dialog.search_placeholder")}
            />
            <div className="flex max-h-80 flex-col gap-1 overflow-y-auto">
              {isLoading ? (
                <div className="grid place-items-center py-6">
                  <LogoSpinner />
                </div>
              ) : pages.length === 0 ? (
                <p className="py-6 text-center text-body-sm-regular text-tertiary">
                  {t("module.page.link_dialog.empty")}
                </p>
              ) : filteredPages.length === 0 ? (
                <p className="py-6 text-center text-body-sm-regular text-tertiary">
                  {t("module.page.link_dialog.no_results")}
                </p>
              ) : (
                filteredPages.map((page) => (
                  <button
                    key={page.id}
                    type="button"
                    disabled={isSubmitting || !page.id}
                    className="flex items-center gap-2.5 rounded-md px-2 py-2 text-left hover:bg-layer-1 disabled:opacity-60"
                    onClick={() => page.id && onPick(page.id)}
                  >
                    <DocumentationOutline className="size-4 shrink-0 text-accent-primary" />
                    <span className="truncate text-body-sm-medium text-primary">{getPageName(page.name)}</span>
                  </button>
                ))
              )}
            </div>
          </div>
        </DialogMain>
      </DialogContent>
    </Dialog>
  );
}

const ModulePageEmptyState = observer(function ModulePageEmptyState(props: Props) {
  const { workspaceSlug, projectId, moduleId } = props;
  // states
  const [isCreating, setIsCreating] = useState(false);
  const [isLinking, setIsLinking] = useState(false);
  const [isTemplateDialogOpen, setIsTemplateDialogOpen] = useState(false);
  const [isLinkDialogOpen, setIsLinkDialogOpen] = useState(false);
  // plane hooks
  const { t } = useTranslation();
  // store hooks
  const { createModulePage, linkModulePage } = useModule();
  const { allowPermissions } = useUserPermissions();
  // derived values
  const canEdit = allowPermissions(
    [EUserPermissions.ADMIN, EUserPermissions.MEMBER],
    EUserPermissionsLevel.PROJECT,
    workspaceSlug,
    projectId
  );

  const handleCreate = async (data: { template_id?: string } = {}) => {
    setIsCreating(true);
    try {
      await createModulePage(workspaceSlug, projectId, moduleId, data);
      setIsTemplateDialogOpen(false);
      setToast({
        type: "success",
        title: t("module.page.toasts.created_title"),
        message: t("module.page.toasts.created_message"),
      });
    } catch (error) {
      setToast({
        type: "error",
        title: t("module.page.toasts.create_error_title"),
        message: errorMessage(error, t("module.page.toasts.create_error_message")),
      });
    } finally {
      setIsCreating(false);
    }
  };

  const handleLink = async (pageId: string) => {
    setIsLinking(true);
    try {
      await linkModulePage(workspaceSlug, projectId, moduleId, pageId);
      setIsLinkDialogOpen(false);
    } catch (error) {
      setToast({
        type: "error",
        title: t("module.page.toasts.link_error_title"),
        message: errorMessage(error, t("module.page.toasts.link_error_message")),
      });
    } finally {
      setIsLinking(false);
    }
  };

  return (
    <>
      <ModulePageTemplateDialog
        isOpen={isTemplateDialogOpen}
        workspaceSlug={workspaceSlug}
        projectId={projectId}
        isSubmitting={isCreating}
        onClose={() => setIsTemplateDialogOpen(false)}
        onPick={(template) => handleCreate({ template_id: template.id })}
      />
      <ModulePageLinkDialog
        isOpen={isLinkDialogOpen}
        workspaceSlug={workspaceSlug}
        projectId={projectId}
        isSubmitting={isLinking}
        onClose={() => setIsLinkDialogOpen(false)}
        onPick={handleLink}
      />
      <div className="h-full w-full overflow-y-auto">
        <EmptyStateDetailed
          align="center"
          assetKey="page"
          title={t("module.page.empty.title")}
          description={t("module.page.empty.description")}
          actions={
            canEdit
              ? [
                  {
                    label: t("module.page.empty.create"),
                    variant: "primary",
                    loading: isCreating && !isTemplateDialogOpen,
                    disabled: isCreating || isLinking,
                    onClick: () => handleCreate(),
                  },
                  {
                    label: t("module.page.empty.create_from_template"),
                    variant: "secondary",
                    disabled: isCreating || isLinking,
                    onClick: () => setIsTemplateDialogOpen(true),
                  },
                  {
                    label: t("module.page.empty.link_existing"),
                    variant: "tertiary",
                    disabled: isCreating || isLinking,
                    onClick: () => setIsLinkDialogOpen(true),
                  },
                ]
              : []
          }
        />
      </div>
    </>
  );
});

const ModulePageLinked = observer(function ModulePageLinked(props: Props & { pageId: string }) {
  const { workspaceSlug, projectId, moduleId, pageId } = props;
  // plane hooks
  const { t } = useTranslation();
  // store hooks
  const { fetchModuleDetails } = useModule();
  const page = usePage({ pageId, storeType });

  // Refresh the module so its page_id reflects a deleted/archived page and the
  // empty state takes over.
  const handleDeleted = () => {
    void fetchModuleDetails(workspaceSlug, projectId, moduleId);
  };

  // A linked private page the user cannot access must not open a broken editor.
  if (page && page.canCurrentUserAccessPage === false) {
    return (
      <div className="flex h-full w-full flex-col items-center justify-center px-4 text-center">
        <h3 className="text-body-md-semibold text-primary">{t("module.page.no_access.title")}</h3>
        <p className="mt-3 max-w-md text-body-xs-regular text-secondary">{t("module.page.no_access.description")}</p>
      </div>
    );
  }

  return (
    <ProjectPageDetail
      workspaceSlug={workspaceSlug}
      projectId={projectId}
      pageId={pageId}
      embedded
      moduleContext={{ workspaceSlug, projectId, moduleId }}
      onDeleted={handleDeleted}
    />
  );
});

/**
 * The module screen's Page tab: the module's linked workspace page, or an
 * empty state that creates, creates from a page template, or links one.
 */
export const ModulePageTab = observer(function ModulePageTab(props: Props) {
  // store hooks
  const { getModuleById } = useModule();
  // derived values
  const moduleDetails = getModuleById(props.moduleId);
  const pageId = moduleDetails?.page_id ?? null;

  if (pageId) return <ModulePageLinked {...props} pageId={pageId} />;
  return <ModulePageEmptyState {...props} />;
});
