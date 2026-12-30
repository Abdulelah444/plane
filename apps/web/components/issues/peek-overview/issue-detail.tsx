// oxlint-disable no-shadow
/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useCallback, useEffect } from "react";
import { observer } from "mobx-react";
// plane imports
import type { EditorRefApi } from "@plane/editor";
import { EFileAssetType } from "@plane/types";
import type { TNameDescriptionLoader } from "@plane/types";
// components
import { useWritingSelectionActions } from "@/components/copilot/writing-selection-actions";
import { InlineEditDialog } from "@/components/copilot/inline-edit-dialog";
import { DescriptionVersionsRoot } from "@/components/core/description-versions";
import { DescriptionInput } from "@/components/editor/rich-text/description-input";
import { useOptionalPageCommentThreads } from "@/components/pages/editor/comment-threads/provider";
import { PageNewCommentButton } from "@/components/pages/editor/comment-threads/new-comment";
import { PageCommentsToggle } from "@/components/pages/editor/comment-threads/toggle";
// hooks
import { useIssueDetail } from "@/hooks/store/use-issue-detail";
import { useProject } from "@/hooks/store/use-project";
import { useProjectState } from "@/hooks/store/use-project-state";
import { useSelectionAI, useSelectionAIMenuItem } from "@/hooks/use-selection-ai";
import { useMember } from "@/hooks/store/use-member";
import { useSurfaceInlineEdit } from "@/hooks/use-surface-inline-edit";
import { useUser } from "@/hooks/store/user";
import useReloadConfirmations from "@/hooks/use-reload-confirmation";
// plane web components
import { IssueTypeSwitcher } from "@/components/issues/issue-type-switcher";
// plane web hooks
// services
import { WorkItemVersionService } from "@/services/issue";
// local components
import type { TIssueOperations } from "../issue-detail";
import { DescriptionOverflow } from "../issue-detail/description-overflow";
import { IssueDetailMetaRow } from "../issue-detail/detail-meta-row";
import { IssueParentDetail } from "../issue-detail/parent";
import { IssueReaction } from "../issue-detail/reactions";
import { IssueTitleInput } from "../title-input";
// services init
const workItemVersionService = new WorkItemVersionService();

type Props = {
  editorRef: React.RefObject<EditorRefApi | null>;
  workspaceSlug: string;
  projectId: string;
  issueId: string;
  issueOperations: TIssueOperations;
  disabled: boolean;
  isArchived: boolean;
  isSubmitting: TNameDescriptionLoader;
  setIsSubmitting: (value: TNameDescriptionLoader) => void;
};

export const PeekOverviewIssueDetails = observer(function PeekOverviewIssueDetails(props: Props) {
  const { editorRef, workspaceSlug, issueId, issueOperations, disabled, isArchived, isSubmitting, setIsSubmitting } =
    props;
  // The peeked description's right-click menu offers "Ask copilot" about the text it opened on.
  const writingSelectionActions = useWritingSelectionActions();
  // The peeks's description gets the same comment contract as the detail page
  // (range/spot anchors); markers open the sheet.
  const commentSelectionActions = useOptionalPageCommentThreads()?.selectionActions;
  // The peek's description gets the same inline AI review dialog as every other
  // writing surface, from its selection bar and its right-click menu.
  const {
    aiHandler: descriptionInlineAiHandler,
    selectionActions: descriptionAiSelectionActions,
    dialogProps: descriptionInlineDialogProps,
  } = useSurfaceInlineEdit({
    workspaceSlug,
    targetLabel: "the work item description",
    getDocument: () => editorRef.current?.getDocumentText() ?? null,
  });
  // store hooks
  const { data: currentUser } = useUser();
  const { getProjectById } = useProject();
  const { getStateById } = useProjectState();
  const {
    issue: { getIssueById },
  } = useIssueDetail();

  const { getUserDetails } = useMember();
  // reload confirmation
  const { setShowAlert } = useReloadConfirmations(isSubmitting === "submitting");

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout>;
    if (isSubmitting === "submitted") {
      setShowAlert(false);
      timer = setTimeout(() => setIsSubmitting("saved"), 2000);
    } else if (isSubmitting === "submitting") {
      setShowAlert(true);
    }
    return () => clearTimeout(timer);
  }, [isSubmitting, setShowAlert, setIsSubmitting]);

  // derived values
  const issue = issueId ? getIssueById(issueId) : undefined;
  // An edit needs the surface's review dialog; an answer or a check needs no editor at all.
  const inlineEditForPeek = useCallback(
    (params: Parameters<NonNullable<typeof descriptionInlineAiHandler.onInlineEdit>>[0]) =>
      descriptionInlineAiHandler.onInlineEdit?.(params) ?? Promise.resolve(null),
    [descriptionInlineAiHandler]
  );
  // What to do with a selected passage, on this work item and in its state.
  const peekSelectionAI = useSelectionAI({
    workspaceSlug,
    document: {
      type: "work item",
      title: issue
        ? `${getProjectById(issue.project_id)?.identifier ?? ""}-${issue.sequence_id}`.replace(/^-/, "")
        : "",
      state: issue ? getStateById(issue.state_id)?.name : undefined,
      surface: "the work item description",
    },
    onInlineEdit: inlineEditForPeek,
  });
  // The review dialog when the surface has one, and the dropdown either way.
  const descriptionAiHandler = { ...descriptionInlineAiHandler, selectionAI: peekSelectionAI };
  const { selectionActions: descriptionAiMenuActions } = useSelectionAIMenuItem(peekSelectionAI);

  if (!issue || !issue.project_id) return <></>;

  const issueDescription =
    issue.description_html !== undefined || issue.description_html !== null
      ? issue.description_html != ""
        ? issue.description_html
        : "<p></p>"
      : undefined;

  return (
    <div className="space-y-4">
      <div className="flex min-h-7 items-center justify-between gap-2">
        <div className="flex min-h-6 min-w-0 flex-1 items-center gap-1.5 text-body-xs-medium">
          {issue.parent_id && (
            <>
              <IssueParentDetail
                workspaceSlug={workspaceSlug}
                projectId={issue.project_id}
                issueId={issueId}
                issue={issue}
                issueOperations={issueOperations}
              />
              <span className="text-tertiary" aria-hidden>
                /
              </span>
            </>
          )}
          <IssueTypeSwitcher issueId={issueId} disabled={isArchived || disabled} />
        </div>
      </div>
      <IssueTitleInput
        workspaceSlug={workspaceSlug}
        projectId={issue.project_id}
        issueId={issue.id}
        isSubmitting={isSubmitting}
        setIsSubmitting={(value) => setIsSubmitting(value)}
        issueOperations={issueOperations}
        disabled={disabled || isArchived}
        value={issue.name}
        containerClassName="-ml-3 [&_textarea]:block [&_textarea]:px-3 [&_textarea]:text-h4-semibold"
        readOnlyClassName="text-h4-semibold"
      />

      <IssueDetailMetaRow
        workspaceSlug={workspaceSlug}
        projectId={issue.project_id}
        issueId={issueId}
        issueOperations={issueOperations}
        disabled={disabled || isArchived}
      />

      <DescriptionOverflow>
        <DescriptionInput
          issueSequenceId={issue.sequence_id}
          containerClassName="-ml-3 border-none"
          disabled={disabled || isArchived}
          editorRef={editorRef}
          entityId={issue.id}
          fileAssetType={EFileAssetType.ISSUE_DESCRIPTION}
          initialValue={issueDescription}
          key={issue.id}
          selectionActions={
            !disabled && !isArchived
              ? {
                  ...commentSelectionActions,
                  ...writingSelectionActions,
                  ...descriptionAiSelectionActions,
                  ...descriptionAiMenuActions,
                }
              : undefined
          }
          aiHandler={descriptionAiHandler}
          onSubmit={async (value, isMigrationUpdate) => {
            if (!issue.id || !issue.project_id) return;
            await issueOperations.update(workspaceSlug, issue.project_id, issue.id, {
              description_html: value.description_html,
              ...(isMigrationUpdate ? { skip_activity: "true" } : {}),
            });
          }}
          setIsSubmitting={(value) => setIsSubmitting(value)}
          projectId={issue.project_id}
          workspaceSlug={workspaceSlug}
        />
      </DescriptionOverflow>

      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          {currentUser && (
            <IssueReaction
              workspaceSlug={workspaceSlug}
              projectId={issue.project_id}
              issueId={issueId}
              currentUser={currentUser}
              disabled={isArchived}
              className="mt-0 shrink-0"
            />
          )}
          <PageNewCommentButton />
          <PageCommentsToggle />
        </div>
        {!disabled && (
          <DescriptionVersionsRoot
            className="shrink-0"
            entityInformation={{
              createdAt: issue.created_at ? new Date(issue.created_at) : new Date(),
              createdByDisplayName: getUserDetails(issue.created_by ?? "")?.display_name ?? "",
              id: issueId,
              isRestoreDisabled: disabled || isArchived,
            }}
            fetchHandlers={{
              listDescriptionVersions: (issueId) =>
                workItemVersionService.listDescriptionVersions(
                  workspaceSlug,
                  issue.project_id?.toString() ?? "",
                  issueId
                ),
              retrieveDescriptionVersion: (issueId, versionId) =>
                workItemVersionService.retrieveDescriptionVersion(
                  workspaceSlug,
                  issue.project_id?.toString() ?? "",
                  issueId,
                  versionId
                ),
            }}
            handleRestore={(descriptionHTML) => editorRef.current?.setEditorValue(descriptionHTML, true)}
            projectId={issue.project_id}
            workspaceSlug={workspaceSlug}
          />
        )}
      </div>
      <InlineEditDialog {...descriptionInlineDialogProps} />
    </div>
  );
});
