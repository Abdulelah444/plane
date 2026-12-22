/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
import { useMemo, useState } from "react";
// plane imports
import { useTranslation } from "@plane/i18n";
import { Button } from "@makeplane/propel/components/button";
import { Menu, MenuContent, MenuItem, MenuTrigger } from "@makeplane/propel/components/menu";
import { DocumentationOutline } from "@makeplane/propel/icons";
import { EIssuesStoreType, type TAICopilotToolResult } from "@plane/types";
// hooks
import { useIssues } from "@/hooks/store/use-issues";
import { EPageStoreType, usePageStore } from "@/hooks/store/use-page-store";
import { useProject } from "@/hooks/store/use-project";
import { useRouterParams } from "@/hooks/store/use-router-params";
// components
import { type TAnswerDocument, answerDocument, answerHtml, answerProseMirror } from "./copilot-answer-document";
import { resolveProjectId } from "./copilot-result-utils";

/**
 * "Save as page" and "Insert into page" for any answer.
 *
 * Both render the same document twice, because Plane stores two shapes (see
 * AGENTS.md): a Page body is ProseMirror JSON (`description_json`), while a
 * work-item description is an HTML string (`description_html`). "Save as page"
 * therefore writes JSON, and "Insert into page" writes HTML — each into the
 * shape its target actually reads.
 */

type Props = {
  workspaceSlug: string;
  content: string;
  results: TAICopilotToolResult[];
};

export const CopilotAnswerActions = observer(function CopilotAnswerActions(props: Props) {
  const { workspaceSlug, content, results } = props;
  const { t } = useTranslation();
  const projectStore = useProject();
  const pageStore = usePageStore(EPageStoreType.PROJECT);
  // The project issue store saves a description change; `issueMap` is what the
  // store has loaded and it tells us whether the target is on screen.
  const { issues: projectIssues, issueMap } = useIssues(EIssuesStoreType.PROJECT);
  const { projectId: routeProjectId } = useRouterParams();
  const [busy, setBusy] = useState<"save" | "insert" | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const resolve = (ref?: string) =>
    resolveProjectId(ref, routeProjectId, projectStore.getProjectById, projectStore.getProjectByIdentifier);
  const projectId = resolve(undefined);

  const document: TAnswerDocument = useMemo(
    () =>
      answerDocument({
        workspaceSlug,
        content,
        results,
        resolveProjectId: resolve,
        fallbackTitle: t("copilot.answer.page_fallback_title"),
        includeSources: true,
      }),
    // Derived from the answer text and its tool results only; `resolve` closes
    // over the route and project stores, which change with the route.
    // oxlint-disable-next-line react-hooks/exhaustive-deps
    [workspaceSlug, content, results, routeProjectId, t]
  );

  const saveAsPage = async () => {
    if (!projectId || busy) return;
    setBusy("save");
    setNotice(null);
    try {
      // A page body is JSON: the editor reads `description_json`, so an answer
      // saved here arrives as real blocks, not one opaque HTML blob.
      const page = await pageStore.createPage({
        name: document.title,
        description_json: answerProseMirror(document),
      });
      setNotice(page?.id ? t("copilot.answer.saved_as_page") : t("copilot.answer.page_failed"));
    } catch {
      setNotice(t("copilot.answer.page_failed"));
    } finally {
      setBusy(null);
    }
  };

  const insertInto = async (issueId: string) => {
    const issue = issueMap[issueId];
    if (!issue || busy) return;
    setBusy("insert");
    setNotice(null);
    try {
      // A work-item description is an HTML string; the server sanitizes it on
      // save, so the fragment is written in the editor's own shape.
      const html = answerHtml(document);
      const project = issue.project_id;
      if (!project) return;
      await projectIssues.updateIssue(workspaceSlug, project, issueId, {
        description_html: `${issue.description_html ?? "<p></p>"}${html}`,
      });
      setNotice(t("copilot.answer.inserted"));
    } catch {
      setNotice(t("copilot.answer.insert_failed"));
    } finally {
      setBusy(null);
    }
  };

  // The work items the answer itself read are the natural insert targets.
  const targets = useMemo(() => {
    const records = results
      .flatMap((result) =>
        ["work_items", "issues"].flatMap((key) => {
          const list = result.result[key];
          return Array.isArray(list) ? list : [];
        })
      )
      .map((entry) => (entry && typeof entry === "object" ? (entry as Record<string, unknown>) : undefined))
      .filter((entry): entry is Record<string, unknown> => Boolean(entry) && typeof entry?.id === "string");
    return records.filter((row, index) => records.findIndex((other) => other.id === row.id) === index);
  }, [results]);

  return (
    <div className="flex flex-wrap items-center gap-1.5" data-testid="copilot-answer-actions">
      <Button
        variant="secondary"
        size="md"
        stretch="auto"
        label={t("copilot.answer.save_as_page")}
        onClick={() => void saveAsPage()}
        disabled={!projectId || busy !== null}
        data-testid="copilot-save-as-page"
      />
      <Menu>
        {/* Propel's MenuTrigger carries no chrome; the styled element is grafted. */}
        <MenuTrigger
          disabled={!projectId || busy !== null}
          render={
            <button
              type="button"
              className="flex items-center gap-1 rounded-md border border-subtle px-2 py-1 text-caption-sm-regular text-secondary hover:bg-layer-2 disabled:opacity-50"
              data-testid="copilot-insert-into-page"
            />
          }
        >
          <DocumentationOutline className="size-3.5" />
          {t("copilot.answer.insert_into_page")}
        </MenuTrigger>
        <MenuContent>
          {targets.length > 0 ? (
            targets.map((target) => (
              <MenuItem
                key={String(target.id)}
                label={String(target.identifier ?? target.name ?? "")}
                onClick={() => void insertInto(String(target.id))}
              />
            ))
          ) : (
            <MenuItem label={t("copilot.answer.no_page_target")} disabled />
          )}
        </MenuContent>
      </Menu>
      {notice && (
        <span className="text-caption-sm-regular text-tertiary" role="status" data-testid="copilot-answer-notice">
          {notice}
        </span>
      )}
    </div>
  );
});
