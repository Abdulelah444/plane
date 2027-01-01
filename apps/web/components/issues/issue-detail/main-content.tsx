// oxlint-disable no-shadow
/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { observer } from "mobx-react";
// plane imports
import { Button } from "@makeplane/propel/components/button";
import { Loader } from "@plane/blocks/skeleton";
import type { EditorRefApi } from "@plane/editor";
import { useTranslation } from "@plane/i18n";
import type { TNameDescriptionLoader } from "@plane/types";
import { EFileAssetType, EIssueServiceType } from "@plane/types";
// components
import { useAskCopilotSelectionAction } from "@/components/copilot/ask-copilot-selection";
import { useWritingSelectionActions } from "@/components/copilot/writing-selection-actions";
import { InlineEditDialog } from "@/components/copilot/inline-edit-dialog";
import {
  IssueDescriptionVersionHistoryProvider,
  useDescriptionVersionHistory,
} from "@/components/issues/issue-detail/description-version-history/context";
import { IssueDescriptionVersionHistoryPane } from "@/components/issues/issue-detail/description-version-history/pane";
import { DescriptionInput } from "@/components/editor/rich-text/description-input";
import { IssueTypeSwitcher } from "@/components/issues/issue-type-switcher";
import { CommentThreadsProvider } from "@/components/issues/issue-detail/comment-threads/provider";
import { CommentThreadPanel } from "@/components/issues/issue-detail/comment-threads/panel";
import { usePageCommentThreads } from "@/components/pages/editor/comment-threads/provider";
import { PageNewCommentButton } from "@/components/pages/editor/comment-threads/new-comment";
import { PageCommentsToggle } from "@/components/pages/editor/comment-threads/toggle";
import { useWorkItemCommentOperations } from "@/components/issues/issue-detail/issue-activity/helper";
// hooks
import { useIssueDetail } from "@/hooks/store/use-issue-detail";
import { useProject } from "@/hooks/store/use-project";
import { useProjectState } from "@/hooks/store/use-project-state";
import { useSelectionAI, useSelectionAIMenuItem } from "@/hooks/use-selection-ai";
import { useSurfaceInlineEdit } from "@/hooks/use-surface-inline-edit";
import { useUser } from "@/hooks/store/user";
import useReloadConfirmations from "@/hooks/use-reload-confirmation";
import useSize from "@/hooks/use-window-size";
// services
// local imports
import { IssueDetailWidgets } from "../issue-detail-widgets";
import { NameDescriptionUpdateStatus } from "../issue-update-status";
import { PeekOverviewProperties } from "../peek-overview/properties";
import { IssueTitleInput } from "../title-input";
import { DescriptionOverflow } from "./description-overflow";
import { IssueDetailMetaRow } from "./detail-meta-row";
import { IssueActivity } from "./issue-activity";
import { IssueParentDetail } from "./parent";
import { IssueReaction } from "./reactions";
import { GenerationRunBanner } from "@/components/copilot/generation-run-banner";
import { mergeGeneratedSections } from "@/components/copilot/template-section-html";
import { FillFromDocument } from "@/components/copilot/fill-from-document";
import { useTemplateSectionHandlers } from "@/hooks/use-template-section-handlers";
import type { TIssueOperations } from "./root";

type Props = {
  workspaceSlug: string;
  projectId: string;
  issueId: string;
  issueOperations: TIssueOperations;
  isEditable: boolean;
  isArchived: boolean;
};

export const IssueMainContent = observer(function IssueMainContent(props: Props) {
  const { workspaceSlug, projectId, issueId, isEditable, isArchived } = props;
  const activityOperations = useWorkItemCommentOperations(workspaceSlug, projectId, issueId);

  return (
    <CommentThreadsProvider
      workspaceSlug={workspaceSlug}
      projectId={projectId}
      issueId={issueId}
      activityOperations={activityOperations}
      enabled={!isArchived && isEditable}
    >
      <IssueDescriptionVersionHistoryProvider>
        <IssueMainContentInner {...props} />
      </IssueDescriptionVersionHistoryProvider>
    </CommentThreadsProvider>
  );
});

const IssueMainContentInner = observer(function IssueMainContentInner(props: Props) {
  const { workspaceSlug, projectId, issueId, issueOperations, isEditable, isArchived } = props;
  // refs
  const editorRef = useRef<EditorRefApi>(null);
  // states
  const [isSubmitting, setIsSubmitting] = useState<TNameDescriptionLoader>("saved");
  const [descriptionRetryState, setDescriptionRetryState] = useState<"idle" | "retrying" | "retried">("idle");
  const [fillFromDocumentOpen, setFillFromDocumentOpen] = useState(false);
  // hooks
  const { t } = useTranslation();
  const windowSize = useSize();
  const { data: currentUser } = useUser();
  const { getProjectById } = useProject();
  const { getStateById } = useProjectState();
  // The description uses the page comment contract (range/spot anchors,
  // margin cards, docked pane) through the provider mounted by the detail root.
  const { selectionActions, setEditorRef } = usePageCommentThreads();
  const { isActive: isDescriptionHistoryOpen } = useDescriptionVersionHistory();
  // The description joins the thread actions with "Ask copilot" over the selection, through both the
  // selection bar's button and the right-click menu's row.
  const writingSelectionActions = useWritingSelectionActions();
  const askCopilotSelectionAction = useAskCopilotSelectionAction();
  // The detail's description also gets the inline AI review dialog every writing
  // surface shares (selection bar + right-click "AI edit"), including "Run in background".
  const {
    aiHandler: descriptionInlineAiHandler,
    selectionActions: descriptionAiSelectionActions,
    dialogProps: descriptionInlineDialogProps,
  } = useSurfaceInlineEdit({
    workspaceSlug,
    targetLabel: "the work item description",
    getDocument: () => editorRef.current?.getDocumentText() ?? null,
  });
  const activityOperations = useWorkItemCommentOperations(workspaceSlug, projectId, issueId);
  // keep the provider's editor ref in sync so threads can be revealed/marked
  useEffect(() => {
    setEditorRef(editorRef);
  }, [setEditorRef, editorRef]);
  const {
    issue: { getIssueById, getIsFetchingIssueDetails },
    peekIssue,
  } = useIssueDetail();
  const { setShowAlert } = useReloadConfirmations(isSubmitting === "submitting");
  // derived values
  const issue = issueId ? getIssueById(issueId) : undefined;
  // The in-document "Regenerate" on a template section reopens the stored run
  // focused on that section; Accept writes only that section back.
  const { handlers: templateSectionHandlers, panel: sectionRegeneratePanel } = useTemplateSectionHandlers({
    workspaceSlug,
    projectId,
    targetKind: "issue",
    targetId: issueId,
    getCurrentHtml: () => issue?.description_html ?? "",
    onApply: (html) => {
      if (issue?.project_id) {
        void issueOperations.update(workspaceSlug, issue.project_id, issue.id, { description_html: html });
      }
    },
  });
  // The project's identifier and a state's name, for the prompt only: the work item
  // carries ids, and these are the words a person sees on screen.
  const identifier = issue
    ? `${getProjectById(issue.project_id ?? "")?.identifier ?? ""}-${issue.sequence_id}`.replace(/^-/, "")
    : "";
  const stateName = issue ? getStateById(issue.state_id ?? "")?.name : undefined;
  // The AI dropdown on a selection: inferred actions for this text, on this work item,
  // its own state included. It reuses the same review dialog as "AI edit".
  // Editing needs the review dialog the surface already has; the dropdown is shown for
  // its suggestions either way (an answer or a check needs no editor at all).
  const inlineEditForDescription = useCallback(
    (params: Parameters<NonNullable<typeof descriptionInlineAiHandler.onInlineEdit>>[0]) =>
      descriptionInlineAiHandler.onInlineEdit?.(params) ?? Promise.resolve(null),
    [descriptionInlineAiHandler]
  );
  const descriptionSelectionAI = useSelectionAI({
    workspaceSlug,
    document: {
      type: "work item",
      title: identifier || (issue?.name ?? ""),
      state: stateName,
      surface: "the work item description",
    },
    onInlineEdit: inlineEditForDescription,
    // A "Do" suggestion is a draft comment, written first and quoted-and-anchored when
    // it is committed: on a work item and a page the one comment flow does both.
    writeCommentPrompt: (instruction) =>
      `${instruction} Write only the comment text. I will add it as a comment on this work item, quoted on the selected text.`,
  });
  const { selectionActions: descriptionAiMenuActions } = useSelectionAIMenuItem(descriptionSelectionAI);
  // The review dialog when the surface has one, and the dropdown either way: an answer or a
  // check needs no editor, so switching the dialog off must not hide the button too.
  const descriptionAiHandler = {
    ...descriptionInlineAiHandler,
    selectionAI: descriptionSelectionAI,
    templateSectionHandlers,
    // The ai-section block's Refresh opens the same Fill-from-document window.
    onRefreshSection: () => setFillFromDocumentOpen(true),
  };
  const descriptionSelectionActions = {
    ...selectionActions,
    ...writingSelectionActions,
    ...askCopilotSelectionAction,
    ...descriptionAiSelectionActions,
    // The right-click menu's one AI row and the selection bar's one AI button open the
    // same dropdown; a missing row on the host that has the dropdown would be a hole.
    ...descriptionAiMenuActions,
  };

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout>;
    if (isSubmitting === "submitted") {
      setShowAlert(false);
      timer = setTimeout(() => setIsSubmitting("saved"), 2000);
    } else if (isSubmitting === "submitting") setShowAlert(true);
    return () => clearTimeout(timer);
  }, [isSubmitting, setShowAlert, setIsSubmitting]);

  if (!issue || !issue.project_id) return <></>;

  const isPeekModeActive = Boolean(peekIssue);

  // `description_html` only arrives with the work item details, so its absence means they are still
  // loading or failed to load. The editor reads `initialValue` once, so it mounts only once it's here.
  // The store keeps its fetching flag after a failed fetch, so it is trusted only until a retry.
  const isDescriptionLoading =
    descriptionRetryState === "retrying" || (descriptionRetryState === "idle" && getIsFetchingIssueDetails(issueId));
  const descriptionState: "loading" | "error" | "loaded" =
    issue.description_html !== undefined ? "loaded" : isDescriptionLoading ? "loading" : "error";

  const handleDescriptionRetry = async () => {
    setDescriptionRetryState("retrying");
    try {
      await issueOperations.fetch(workspaceSlug, projectId, issueId);
    } finally {
      setDescriptionRetryState("retried");
    }
  };

  return (
    <>
      <div className="flex flex-col gap-4 pb-6">
        <div className="flex flex-col gap-5">
          <div className="flex h-6 items-center justify-between gap-4">
            <div className="flex min-h-6 min-w-0 flex-1 items-center gap-1.5 text-body-xs-medium">
              {issue.parent_id && (
                <>
                  <IssueParentDetail
                    workspaceSlug={workspaceSlug}
                    projectId={projectId}
                    issueId={issueId}
                    issue={issue}
                    issueOperations={issueOperations}
                  />
                  <span className="text-tertiary" aria-hidden>
                    /
                  </span>
                </>
              )}
              <IssueTypeSwitcher issueId={issueId} disabled={isArchived || !isEditable} />
            </div>
            <div className="flex shrink-0 items-center gap-3">
              <NameDescriptionUpdateStatus isSubmitting={isSubmitting} />
            </div>
          </div>

          <IssueTitleInput
            workspaceSlug={workspaceSlug}
            projectId={issue.project_id}
            issueId={issue.id}
            isSubmitting={isSubmitting}
            setIsSubmitting={(value) => setIsSubmitting(value)}
            issueOperations={issueOperations}
            disabled={isArchived || !isEditable}
            value={issue.name}
            containerClassName="-ml-3 [&_textarea]:block [&_textarea]:px-3 [&_textarea]:text-h3-semibold"
            readOnlyClassName="text-h3-semibold"
          />
        </div>

        <IssueDetailMetaRow
          workspaceSlug={workspaceSlug}
          projectId={projectId}
          issueId={issueId}
          issueOperations={issueOperations}
          disabled={isArchived || !isEditable}
        />

        {/* A finished, unaccepted generation run waits here: Review opens the
            window, Dismiss resolves it. */}
        <GenerationRunBanner
          workspaceSlug={workspaceSlug}
          projectId={issue.project_id ?? ""}
          targetKind="issue"
          targetId={issue.id}
          onAccept={({ run, useGenerated, discarded }) => {
            const html = mergeGeneratedSections(
              issue.description_html ?? "",
              run,
              run.template_id,
              useGenerated,
              discarded
            );
            if (html && issue.project_id) {
              void issueOperations.update(workspaceSlug, issue.project_id, issue.id, { description_html: html });
            }
          }}
        />

        {/* The work item page's "Fill from document" entry: a template picker
            plus the generation window, merged into the description on Accept. */}
        {isEditable && !isArchived && issue.project_id && (
          <div className="flex items-center gap-2">
            <Button
              variant="secondary"
              size="sm"
              stretch="auto"
              label="Fill from document"
              onClick={() => setFillFromDocumentOpen(true)}
            />
            <FillFromDocument
              workspaceSlug={workspaceSlug}
              projectId={issue.project_id}
              kind="task"
              targetKind="issue"
              targetId={issue.id}
              getCurrentHtml={() => issue.description_html ?? ""}
              onApply={(html) => {
                if (issue.project_id) {
                  void issueOperations.update(workspaceSlug, issue.project_id, issue.id, { description_html: html });
                }
              }}
              open={fillFromDocumentOpen}
              onOpenChange={setFillFromDocumentOpen}
            />
          </div>
        )}

        {isDescriptionHistoryOpen ? (
          <IssueDescriptionVersionHistoryPane
            wrapperClassName="min-h-[420px]"
            editorRef={editorRef}
            isArchived={isArchived}
            isEditable={isEditable}
            issueId={issueId}
            projectId={issue.project_id}
            workspaceSlug={workspaceSlug}
          />
        ) : descriptionState === "loading" ? (
          <Loader className="space-y-2">
            <Loader.Item width="100%" height="14px" />
            <Loader.Item width="50%" height="14px" />
          </Loader>
        ) : descriptionState === "error" ? (
          <div className="flex items-center gap-2 py-2 text-body-xs-regular text-tertiary">
            <span>{t("issue.description_load_failed")}</span>
            <Button
              variant="ghost"
              size="sm"
              stretch="auto"
              label={t("common.retry")}
              onClick={() => void handleDescriptionRetry()}
            />
          </div>
        ) : (
          <DescriptionOverflow>
            <DescriptionInput
              issueSequenceId={issue.sequence_id}
              containerClassName="-ml-6 border-none p-0! pl-6!"
              disabled={isArchived || !isEditable}
              editorRef={editorRef}
              entityId={issue.id}
              fileAssetType={EFileAssetType.ISSUE_DESCRIPTION}
              initialValue={issue.description_html}
              key={issue.id}
              selectionActions={isEditable && !isArchived ? descriptionSelectionActions : undefined}
              aiHandler={isEditable && !isArchived ? descriptionAiHandler : undefined}
              onSubmit={async (value, isMigrationUpdate) => {
                if (!issue.id || !issue.project_id) return;
                await issueOperations.update(workspaceSlug, issue.project_id, issue.id, {
                  description_html: value.description_html,
                  ...(isMigrationUpdate ? { skip_activity: "true" } : {}),
                });
              }}
              projectId={issue.project_id}
              setIsSubmitting={(value) => setIsSubmitting(value)}
              workspaceSlug={workspaceSlug}
            />
          </DescriptionOverflow>
        )}
        <InlineEditDialog {...descriptionInlineDialogProps} />
        {sectionRegeneratePanel}

        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            {currentUser && (
              <IssueReaction
                className="mt-0 shrink-0"
                workspaceSlug={workspaceSlug}
                projectId={projectId}
                issueId={issueId}
                currentUser={currentUser}
                disabled={isArchived}
              />
            )}
            <PageNewCommentButton />
            <PageCommentsToggle />
          </div>
        </div>
      </div>

      <IssueDetailWidgets
        workspaceSlug={workspaceSlug}
        projectId={projectId}
        issueId={issueId}
        disabled={!isEditable || isArchived}
        renderWidgetModals={!isPeekModeActive}
        issueServiceType={EIssueServiceType.ISSUES}
      />

      {windowSize[0] < 768 && (
        <PeekOverviewProperties
          workspaceSlug={workspaceSlug}
          projectId={projectId}
          issueId={issueId}
          issueOperations={issueOperations}
          disabled={!isEditable || isArchived}
        />
      )}

      <IssueActivity workspaceSlug={workspaceSlug} projectId={projectId} issueId={issueId} disabled={isArchived} />

      <CommentThreadPanel
        workspaceSlug={workspaceSlug}
        projectId={projectId}
        issueId={issueId}
        activityOperations={activityOperations}
        disabled={isArchived || !isEditable}
      />
    </>
  );
});
