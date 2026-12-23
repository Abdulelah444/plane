/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useId, useMemo } from "react";
import uniq from "lodash-es/uniq";
import { observer } from "mobx-react";
// plane package imports
import type { TActivityFilters } from "@plane/constants";
import { E_SORT_ORDER, EActivityFilterType, defaultActivityFilters } from "@plane/constants";
import { useLocalStorage } from "@plane/hooks";
// i18n
import { useTranslation } from "@plane/i18n";
//types
import type { TFileSignedURLResponse, TIssueComment } from "@plane/types";
// components
import { useWritingSelectionActions } from "@/components/copilot/writing-selection-actions";
import { CommentCreate } from "@/components/comments/comment-create";
import {
  useOptionalCommentThreads,
  type TPendingCommentQuote,
} from "@/components/issues/issue-detail/comment-threads/provider";
// hooks
import { useProject } from "@/hooks/store/use-project";
// local imports
import { IssueActivityCommentRoot } from "./activity-comment-root";
import type { TActivityTab } from "./activity-tabs";
import { ActivityTabs, getActivityTabId, getActivityTabPanelId } from "./activity-tabs";
import { useWorkItemCommentOperations } from "./helper";
import { ActivitySortRoot } from "./sort-root";
import { ActivityFilterRoot } from "./filter-root";

type TIssueActivity = {
  workspaceSlug: string;
  projectId: string;
  issueId: string;
  disabled?: boolean;
  isIntakeIssue?: boolean;
};

type TActivityTabKey = "all" | "activity" | "comment";

const DEFAULT_ACTIVITY_TAB: TActivityTabKey = "all";

/** Filters each activity tab covers; the filter menu refines within the active tab. */
const ACTIVITY_TAB_FILTERS: Record<TActivityTabKey, TActivityFilters[]> = {
  all: defaultActivityFilters,
  activity: [EActivityFilterType.ACTIVITY, EActivityFilterType.STATE, EActivityFilterType.ASSIGNEE],
  comment: [EActivityFilterType.COMMENT],
};

const isActivityTabKey = (key: string | null | undefined): key is TActivityTabKey =>
  !!key && Object.prototype.hasOwnProperty.call(ACTIVITY_TAB_FILTERS, key);

/** Stable fallback so the composer memo doesn't rebuild when there are no pending quotes. */
const EMPTY_PENDING_QUOTES: TPendingCommentQuote[] = [];

export type TActivityOperations = {
  createComment: (data: Partial<TIssueComment>) => Promise<TIssueComment>;
  updateComment: (commentId: string, data: Partial<TIssueComment>) => Promise<void>;
  removeComment: (commentId: string) => Promise<void>;
  uploadCommentAsset: (blockId: string, file: File, commentId?: string) => Promise<TFileSignedURLResponse>;
};

export const IssueActivity = observer(function IssueActivity(props: TIssueActivity) {
  const { workspaceSlug, projectId, issueId, disabled = false, isIntakeIssue = false } = props;
  // i18n
  const { t } = useTranslation();
  // hooks
  const { setValue: setFilterValue, storedValue: selectedFilters } = useLocalStorage(
    "issue_activity_filters",
    defaultActivityFilters
  );
  const { setValue: setSortOrder, storedValue: sortOrder } = useLocalStorage("activity_sort_order", E_SORT_ORDER.ASC);

  const { getProjectById } = useProject();

  const { setValue: setActiveTabKey, storedValue: storedActiveTabKey } = useLocalStorage<string>(
    "issue_activity_active_tab",
    DEFAULT_ACTIVITY_TAB
  );
  const tabIdPrefix = useId();

  const activityTabs: TActivityTab<TActivityTabKey>[] = [
    { key: "all", label: t("common.all") },
    { key: "activity", label: t("common.activity") },
    { key: "comment", label: t("common.comments") },
  ];
  const activeTabKey = isActivityTabKey(storedActiveTabKey) ? storedActiveTabKey : DEFAULT_ACTIVITY_TAB;
  const activeTabFilters = ACTIVITY_TAB_FILTERS[activeTabKey];
  // Filters chosen in the filter menu, narrowed to the active tab. Falls back to the whole tab when
  // none of the chosen filters belong to it, so a tab never renders empty because of another tab's choice.
  const chosenTabFilters = activeTabFilters.filter((filter) =>
    (selectedFilters ?? defaultActivityFilters).includes(filter)
  );
  const effectiveFilters = chosenTabFilters.length > 0 ? chosenTabFilters : activeTabFilters;

  // toggle filter within the active tab
  const toggleFilter = (filter: TActivityFilters) => {
    const nextTabFilters = effectiveFilters.includes(filter)
      ? effectiveFilters.filter((f) => f !== filter)
      : [...effectiveFilters, filter];
    if (nextTabFilters.length === 0) return; // Ensure at least one filter is applied
    const otherFilters = (selectedFilters ?? defaultActivityFilters).filter((f) => !activeTabFilters.includes(f));
    setFilterValue(uniq([...otherFilters, ...nextTabFilters]));
  };

  const toggleSortOrder = () => {
    setSortOrder(sortOrder === E_SORT_ORDER.ASC ? E_SORT_ORDER.DESC : E_SORT_ORDER.ASC);
  };

  // helper hooks
  const activityOperations = useWorkItemCommentOperations(workspaceSlug, projectId, issueId);
  const commentThreads = useOptionalCommentThreads();
  const pendingQuotes = commentThreads?.pendingQuotes ?? EMPTY_PENDING_QUOTES;
  const threadCount = commentThreads?.getThreads().length ?? 0;
  // What the composer's selection bar offers besides the thread's Comment button.
  const writingSelectionActions = useWritingSelectionActions();

  const project = getProjectById(projectId);
  const renderCommentCreationBox = useMemo(
    () => (
      <CommentCreate
        workspaceSlug={workspaceSlug}
        entityId={issueId}
        activityOperations={activityOperations}
        projectId={projectId}
        quotes={pendingQuotes.map((quote) => ({
          threadId: quote.threadId,
          text: quote.text,
          target: quote.target,
        }))}
        onClearQuote={commentThreads ? (threadId) => commentThreads.removePendingQuote(threadId) : undefined}
        onSubmitQuote={async (data, quotes) => {
          if (!commentThreads) return undefined;
          // Rebuild each anchor from the quote it names: the composer only hands
          // back text/target, so prefix and suffix come from the pending quote.
          const anchors = quotes.map((quote) => {
            const pending = pendingQuotes.find((item) => item.threadId === quote.threadId);
            return {
              thread_id: quote.threadId,
              quoted_text: quote.text,
              prefix: pending?.prefix ?? "",
              suffix: pending?.suffix ?? "",
              target: quote.target,
            };
          });
          const comment = await commentThreads.submitAnchoredComment(data, anchors);
          return comment?.id as string | undefined;
        }}
        selectionActions={writingSelectionActions}
      />
    ),
    [workspaceSlug, issueId, activityOperations, projectId, pendingQuotes, commentThreads, writingSelectionActions]
  );
  if (!project) return <></>;

  const tabPanelId = getActivityTabPanelId(tabIdPrefix);
  const showCommentBox = !disabled && activeTabKey !== "activity";

  return (
    <div className="py-8">
      <ActivityTabs
        tabs={activityTabs}
        activeTab={activeTabKey}
        onTabChange={(key) => setActiveTabKey(key)}
        idPrefix={tabIdPrefix}
        ariaLabel={t("common.activity")}
        actionsElement={
          <>
            {commentThreads && threadCount > 0 && (
              <button
                type="button"
                onClick={() => commentThreads.openThreads()}
                className="inline-flex items-center gap-1 rounded-sm px-2 py-1 text-body-xs-medium text-tertiary hover:bg-surface-2 hover:text-primary"
                data-testid="open-threads"
              >
                {t("issue.comments.thread.panel.list_title")}
                <span className="text-tertiary">({threadCount})</span>
              </button>
            )}
            {activeTabFilters.length > 1 && (
              <ActivityFilterRoot
                selectedFilters={effectiveFilters}
                toggleFilter={toggleFilter}
                isIntakeIssue={isIntakeIssue}
                projectId={projectId}
                filterKeys={activeTabFilters}
              />
            )}
            <ActivitySortRoot sortOrder={sortOrder || E_SORT_ORDER.ASC} toggleSort={toggleSortOrder} />
          </>
        }
      />

      {/* rendering activity */}
      <div
        id={tabPanelId}
        role="tabpanel"
        aria-labelledby={getActivityTabId(tabIdPrefix, activeTabKey)}
        className="flex flex-col gap-5 py-6"
      >
        <div className="min-h-[200px]">
          <div className="space-y-3">
            {showCommentBox && sortOrder === E_SORT_ORDER.DESC && renderCommentCreationBox}
            <IssueActivityCommentRoot
              projectId={projectId}
              workspaceSlug={workspaceSlug}
              isIntakeIssue={isIntakeIssue}
              issueId={issueId}
              selectedFilters={effectiveFilters}
              activityOperations={activityOperations}
              showAccessSpecifier={!!project.anchor}
              disabled={disabled}
              sortOrder={sortOrder || E_SORT_ORDER.ASC}
            />
            {showCommentBox && sortOrder === E_SORT_ORDER.ASC && renderCommentCreationBox}
          </div>
        </div>
      </div>
    </div>
  );
});
