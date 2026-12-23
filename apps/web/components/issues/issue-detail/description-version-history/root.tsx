/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useCallback, useMemo, useState } from "react";
import { observer } from "mobx-react";
import { useSearchParams } from "next/navigation";
import useSWR from "swr";
// plane imports
import { Button } from "@makeplane/propel/components/button";
import { useTranslation } from "@plane/i18n";
import type { TDescriptionVersion, TDescriptionVersionDetails, TDescriptionVersionsListResponse } from "@plane/types";
import { cn } from "@plane/utils";
// local imports
import { useDescriptionVersionOperations } from "./operations";
import { IssueDescriptionVersionHistoryPanel } from "./panel";
import { ISSUE_DESCRIPTION_VERSION_HISTORY_QUERY_PARAM, writeDescriptionVersionParam } from "./query-param";
import { pickVersionParams } from "./version-history-list";

type Props = {
  className?: string;
  /** Puts a version's HTML into the live description; that save snapshots the body it replaces. */
  handleRestore: (descriptionHTML: string) => Promise<void>;
  isArchived: boolean;
  isEditable: boolean;
  issueId: string;
  /** Puts the live description back. */
  onClose: () => void;
  /** Called when a restore failed, so the actions can say so instead of looking idle. */
  onRestoreFailed: () => void;
  projectId: string;
  workspaceSlug: string;
};

/**
 * A work item's description history: the grouped list of saved versions beside a read-only preview of the
 * one picked, with the restore action under it. Pages get the same two panes in their navigation pane.
 *
 * Restoring is a manual revert: the picked version's HTML goes into the description editor, whose save path
 * stores the body being replaced as a new version first, so a revert can be reverted in turn.
 */
export const IssueDescriptionVersionHistory = observer(function IssueDescriptionVersionHistory(props: Props) {
  const {
    className,
    handleRestore,
    isArchived,
    isEditable,
    issueId,
    onClose,
    onRestoreFailed,
    projectId,
    workspaceSlug,
  } = props;
  // navigation
  const searchParams = useSearchParams();
  const activeVersionId = searchParams.get(ISSUE_DESCRIPTION_VERSION_HISTORY_QUERY_PARAM);
  // states
  const [isRestoring, setIsRestoring] = useState(false);
  const [restoreFailed, setRestoreFailed] = useState(false);
  // translation
  const { t } = useTranslation();
  // hooks
  const { fetchDescriptionVersions, retrieveDescriptionVersion } = useDescriptionVersionOperations();
  // derived values
  const canRestore = isEditable && !isArchived;

  // the saved versions, newest first
  const {
    data: versionsListResponse,
    error: versionsListError,
    isValidating: isValidatingVersions,
    mutate: mutateVersionsList,
  } = useSWR<TDescriptionVersionsListResponse>(
    issueId ? `ISSUE_DESCRIPTION_VERSIONS_LIST_${issueId}` : null,
    issueId ? () => fetchDescriptionVersions(workspaceSlug, projectId, issueId) : null
  );
  const versions = Array.isArray(versionsListResponse?.results) ? versionsListResponse.results : undefined;

  // the picked version's body
  const {
    data: activeVersionResponse,
    error: activeVersionError,
    isValidating: isValidatingVersionDetails,
    mutate: mutateVersionDetails,
  } = useSWR<TDescriptionVersionDetails>(
    issueId && activeVersionId ? `ISSUE_DESCRIPTION_VERSION_DETAILS_${activeVersionId}` : null,
    issueId && activeVersionId
      ? () => retrieveDescriptionVersion(workspaceSlug, projectId, issueId, activeVersionId)
      : null
  );
  const activeVersionDescription = activeVersionResponse?.description_html ?? undefined;
  const activeVersionDetails: TDescriptionVersion | undefined = useMemo(
    () => versions?.find((version) => version.id === activeVersionId) ?? activeVersionResponse,
    [versions, activeVersionId, activeVersionResponse]
  );

  const handleNavigation = useCallback(
    (direction: "prev" | "next") => {
      const next = pickVersionParams(
        activeVersionId,
        (versions ?? []).map((version) => version.id),
        direction === "prev" ? "older" : "newer"
      );
      if (next !== undefined) writeDescriptionVersionParam(next);
    },
    [activeVersionId, versions]
  );

  const handleRestoreVersion = useCallback(async () => {
    if (!canRestore || isRestoring || !activeVersionDescription) return;
    setIsRestoring(true);
    setRestoreFailed(false);
    try {
      await handleRestore(activeVersionDescription);
      // the restored body is a saved version of its own now; show it without a reload
      void mutateVersionsList();
      writeDescriptionVersionParam(null);
    } catch (error) {
      console.error("Error restoring the description version:", error);
      setRestoreFailed(true);
      onRestoreFailed();
    } finally {
      setIsRestoring(false);
    }
  }, [activeVersionDescription, canRestore, handleRestore, isRestoring, mutateVersionsList, onRestoreFailed]);

  return (
    <div className={cn("flex h-full min-h-0 flex-col", className)}>
      <div className="min-h-0 flex-1">
        <IssueDescriptionVersionHistoryPanel
          activeVersionId={activeVersionId}
          detailsError={activeVersionError}
          isDetailsValidating={isValidatingVersionDetails}
          isListValidating={isValidatingVersions}
          onClose={onClose}
          onNavigate={handleNavigation}
          onRetryDetails={() => void mutateVersionDetails()}
          onRetryList={() => void mutateVersionsList()}
          onVersionClick={writeDescriptionVersionParam}
          projectId={projectId}
          versionDescription={activeVersionDescription}
          versionDetails={activeVersionDetails}
          versions={versions}
          versionsError={versionsListError}
          workspaceSlug={workspaceSlug}
        />
      </div>

      <div className="mt-3 flex shrink-0 items-center justify-between gap-2 border-t border-subtle pt-3">
        <Button
          variant="ghost"
          size="sm"
          stretch="auto"
          label={t("issue.description_versions.back_to_description")}
          onClick={onClose}
        />
        {activeVersionId && canRestore && (
          <div className="flex items-center gap-2">
            <Button
              variant="ghost"
              size="sm"
              stretch="auto"
              label={t("common.cancel")}
              onClick={() => writeDescriptionVersionParam(null)}
            />
            <Button
              variant="primary"
              size="sm"
              stretch="auto"
              loading={isRestoring}
              disabled={!activeVersionDescription}
              onClick={() => void handleRestoreVersion()}
              label={
                isRestoring
                  ? t("issue.description_versions.restoring")
                  : t("issue.description_versions.restore_version")
              }
            />
          </div>
        )}
      </div>
      {restoreFailed && (
        <p className="mt-1 shrink-0 text-right text-caption-sm-regular text-danger-primary">
          {t("issue.description_versions.restore_failed")}
        </p>
      )}
    </div>
  );
});
