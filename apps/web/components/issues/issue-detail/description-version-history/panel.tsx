/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useRef } from "react";
import { observer } from "mobx-react";
// plane imports
import { Avatar } from "@makeplane/propel/components/avatar";
import { Badge } from "@makeplane/propel/components/badge";
import { Button } from "@makeplane/propel/components/button";
import { Icon } from "@makeplane/propel/components/icon";
import { IconButton } from "@makeplane/propel/components/icon-button";
import { Tooltip } from "@makeplane/propel/components/tooltip";
import {
  ChevronLeftOutline,
  ChevronRightOutline,
  CloseOutline,
  CopyOutline,
  ShowOutline,
} from "@makeplane/propel/icons";
import { Loader } from "@plane/blocks/skeleton";
import { setToast } from "@plane/blocks/toast";
import type { EditorRefApi } from "@plane/editor";
import { useTranslation } from "@plane/i18n";
import type { TDescriptionVersion } from "@plane/types";
import { cn, getFileURL, renderFormattedDate, renderFormattedTime } from "@plane/utils";
// components
import { RichTextEditor } from "@/components/editor/rich-text";
// hooks
import { useMember } from "@/hooks/store/use-member";
import { useWorkspace } from "@/hooks/store/use-workspace";
// local imports
import { IssueDescriptionVersionHistoryList } from "./version-history-list";

type Props = {
  className?: string;
  activeVersionId: string | null;
  /** Set when the picked version could not be read; the preview offers a retry instead of a body. */
  detailsError: unknown;
  isDetailsValidating: boolean;
  isListValidating: boolean;
  /** Puts the live description back and closes the history. */
  onClose: () => void;
  onNavigate: (direction: "prev" | "next") => void;
  onRetryDetails: () => void;
  onRetryList: () => void;
  onVersionClick: (versionId: string | null) => void;
  projectId: string;
  /** The picked version's HTML, undefined while it loads. */
  versionDescription: string | undefined;
  versionDetails: TDescriptionVersion | undefined;
  versions: TDescriptionVersion[] | undefined;
  versionsError: unknown;
  workspaceSlug: string;
};

/**
 * The two panes of a work item's description history, after the pages' navigation pane panel: the grouped
 * list of saved versions, and a read-only preview of the one picked (or, for the newest row, a note that
 * the description on the left is the current one).
 */
export const IssueDescriptionVersionHistoryPanel = observer(function IssueDescriptionVersionHistoryPanel(props: Props) {
  const {
    className,
    activeVersionId,
    detailsError,
    isDetailsValidating,
    isListValidating,
    onClose,
    onNavigate,
    onRetryDetails,
    onRetryList,
    onVersionClick,
    projectId,
    versionDescription,
    versionDetails,
    versions,
    versionsError,
    workspaceSlug,
  } = props;
  // refs
  const editorRef = useRef<EditorRefApi>(null);
  // store hooks
  const { getUserDetails } = useMember();
  const { getWorkspaceBySlug } = useWorkspace();
  // derived values
  const workspaceId = getWorkspaceBySlug(workspaceSlug)?.id;
  const versionCreator = versionDetails?.owned_by ? getUserDetails(versionDetails.owned_by) : null;
  const activeVersionIndex = versions?.findIndex((version) => version.id === activeVersionId) ?? -1;
  const isPrevDisabled = activeVersionIndex < 0 || activeVersionIndex >= (versions?.length ?? 0) - 1;
  const isNextDisabled = activeVersionIndex <= 0;
  // translation
  const { t } = useTranslation();

  const handleCopyMarkdown = () => {
    if (!editorRef.current) return;
    if (!editorRef.current.copyMarkdownToClipboard()) return;
    setToast({
      type: "success",
      title: t("toast.success"),
      message: t("issue.description_versions.copied_markdown"),
    });
  };

  return (
    <div className={cn("flex h-full min-h-0 flex-col", className)}>
      <div className="mb-2 flex h-6 shrink-0 items-center justify-between gap-2">
        <h3 className="text-body-sm-medium text-primary">{t("issue.description_versions.version_history")}</h3>
        <IconButton
          variant="ghost"
          size="xs"
          icon={<Icon icon={CloseOutline} />}
          onClick={onClose}
          aria-label={t("issue.description_versions.back_to_description")}
        />
      </div>
      <div className="vertical-scrollbar scrollbar-sm max-h-[45%] shrink-0 overflow-y-auto pb-2">
        <IssueDescriptionVersionHistoryList
          activeVersionId={activeVersionId}
          isValidating={isListValidating}
          onRetry={onRetryList}
          onVersionClick={onVersionClick}
          versions={versions}
          versionsError={versionsError}
        />
      </div>

      <div className="mt-2 flex min-h-0 flex-1 flex-col rounded-md border border-subtle">
        <div className="flex h-9 shrink-0 items-center justify-between gap-2 border-b border-subtle px-2">
          <div className="flex min-w-0 items-center gap-1.5">
            {versionDetails ? (
              <>
                <span className="flex-shrink-0">
                  <Avatar
                    alt={versionCreator?.display_name}
                    fallback={versionCreator?.display_name?.[0]?.toUpperCase()}
                    size="2xs"
                    src={getFileURL(versionCreator?.avatar_url ?? "")}
                  />
                </span>
                <span className="truncate text-caption-sm-regular text-secondary">
                  {`${renderFormattedDate(versionDetails.last_saved_at)}, ${renderFormattedTime(versionDetails.last_saved_at)}`}
                </span>
              </>
            ) : (
              <Badge
                variant="brand"
                size="sm"
                startIcon={<Icon icon={ShowOutline} />}
                label={t("issue.description_versions.current_version")}
              />
            )}
          </div>
          <div className="flex flex-shrink-0 items-center">
            <Tooltip label={t("common.actions.copy_markdown")}>
              <IconButton
                type="button"
                variant="ghost"
                size="xs"
                onClick={handleCopyMarkdown}
                disabled={!versionDescription}
                icon={<Icon icon={CopyOutline} />}
                aria-label={t("common.actions.copy_markdown")}
              />
            </Tooltip>
            {activeVersionId && (
              <>
                <button
                  type="button"
                  onClick={() => onNavigate("prev")}
                  className={cn(
                    "grid size-6 place-items-center rounded-sm text-secondary transition-colors outline-none",
                    { "hover:bg-layer-1": !isPrevDisabled, "opacity-50": isPrevDisabled }
                  )}
                  disabled={isPrevDisabled}
                  aria-label={t("issue.description_versions.older_version")}
                >
                  <Icon icon={ChevronLeftOutline} />
                </button>
                <button
                  type="button"
                  onClick={() => onNavigate("next")}
                  className={cn(
                    "grid size-6 place-items-center rounded-sm text-secondary transition-colors outline-none",
                    { "hover:bg-layer-1": !isNextDisabled, "opacity-50": isNextDisabled }
                  )}
                  disabled={isNextDisabled}
                  aria-label={t("issue.description_versions.newer_version")}
                >
                  <Icon icon={ChevronRightOutline} />
                </button>
              </>
            )}
          </div>
        </div>
        <div className="vertical-scrollbar scrollbar-sm min-h-0 flex-1 overflow-y-auto px-3 py-2">
          {!activeVersionId ? (
            <p className="text-body-sm-regular text-tertiary">
              {t("issue.description_versions.current_version_description")}
            </p>
          ) : detailsError ? (
            <div className="flex flex-col items-start gap-2">
              <p className="text-caption-md-regular text-secondary">
                {t("issue.description_versions.load_error_description")}
              </p>
              <Button
                variant="ghost"
                size="sm"
                stretch="auto"
                loading={isDetailsValidating}
                onClick={onRetryDetails}
                label={t("issue.description_versions.try_again")}
              />
            </div>
          ) : versionDescription && workspaceId ? (
            <RichTextEditor
              key={activeVersionId}
              editable={false}
              containerClassName="p-0! border-none"
              editorClassName="p-0!"
              id={activeVersionId}
              initialValue={versionDescription}
              projectId={projectId}
              ref={editorRef}
              workspaceId={workspaceId}
              workspaceSlug={workspaceSlug}
            />
          ) : (
            <div className="space-y-1">
              <Loader.Item width="80%" height="15px" />
              <Loader.Item width="95%" height="15px" />
              <Loader.Item width="60%" height="15px" />
            </div>
          )}
        </div>
      </div>
    </div>
  );
});
