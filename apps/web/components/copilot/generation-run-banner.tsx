/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useCallback, useEffect, useState } from "react";
import { observer } from "mobx-react";
// plane imports
import { Button } from "@makeplane/propel/components/button";
import { useTranslation } from "@plane/i18n";
import { TemplateGenerationService } from "@plane/services";
import type { TGenerationRun } from "@plane/services";
// local imports
import { TemplateGenerationPanel } from "./template-generation-panel";

const generationService = new TemplateGenerationService();

type Props = {
  workspaceSlug: string;
  projectId: string;
  targetKind: "issue" | "page";
  targetId: string;
  /**
   * Called once per run, with the whole run and the user's per-section decisions.
   * The host merges the result into the document in a single write.
   */
  onAccept: (result: {
    run: TGenerationRun;
    useGenerated: Record<string, boolean>;
    discarded: Record<string, boolean>;
  }) => void;
};

/**
 * A small banner on a work item or Page that has a finished, unaccepted run.
 *
 * A finished run waits for the person: this shows "Ready to review" with Review
 * (opens the generation window on that run) and Dismiss (resolves the run as
 * dismissed). It never shows for a running or already resolved run.
 */
export const GenerationRunBanner = observer(function GenerationRunBanner(props: Props) {
  const { workspaceSlug, projectId, targetKind, targetId, onAccept } = props;
  const { t } = useTranslation();
  const [run, setRun] = useState<TGenerationRun | null>(null);
  const [reviewing, setReviewing] = useState(false);

  // Find a finished, unaccepted run for this target. The list endpoint returns
  // only runs that still matter (running, or finished but not yet resolved).
  const refresh = useCallback(() => {
    void generationService
      .listForTarget(workspaceSlug, projectId, targetKind, targetId)
      .then((runs) => {
        const finished = runs.find((candidate) => candidate.status !== "running" && candidate.status !== "pending");
        setRun(finished ?? null);
        return runs;
      })
      .catch(() => setRun(null));
  }, [workspaceSlug, projectId, targetKind, targetId]);

  useEffect(() => {
    refresh();
  }, [refresh]);

  if (!run) return null;

  const dismiss = () => {
    void generationService
      .resolve(workspaceSlug, projectId, run.template_id, run.id, "dismissed")
      .then(() => setRun(null));
  };

  return (
    <>
      <div className="flex flex-wrap items-center gap-2 rounded-sm border border-accent-subtle bg-accent-subtle/30 px-3 py-2">
        <span className="text-body-sm-medium text-accent-primary">
          {t("copilot.template_generation.ready_to_review_banner")}
        </span>
        <div className="ml-auto flex items-center gap-1.5">
          <Button
            variant="primary"
            size="sm"
            stretch="auto"
            label={t("copilot.template_generation.review")}
            onClick={() => setReviewing(true)}
          />
          <Button
            variant="secondary"
            size="sm"
            stretch="auto"
            label={t("copilot.template_generation.dismiss")}
            onClick={dismiss}
          />
        </div>
      </div>

      {reviewing && (
        <TemplateGenerationPanel
          workspaceSlug={workspaceSlug}
          projectId={projectId}
          templateId={run.template_id}
          targetKind={targetKind}
          targetId={targetId}
          initialRunId={run.id}
          onClose={() => {
            setReviewing(false);
            // The panel may have accepted or dismissed the run; re-read it so the
            // banner reflects the new state.
            refresh();
          }}
          onAccept={(result) => {
            onAccept(result);
            setReviewing(false);
            setRun(null);
          }}
        />
      )}
    </>
  );
});
