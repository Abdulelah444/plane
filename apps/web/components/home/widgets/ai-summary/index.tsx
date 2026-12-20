/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useCallback, useState } from "react";
import { observer } from "mobx-react";
import { Link } from "react-router";
import ReactMarkdown from "react-markdown";
// plane imports
import { useTranslation } from "@plane/i18n";
import { EUserPermissions, EUserPermissionsLevel } from "@plane/constants";
import type { THomeWidgetProps } from "@plane/types";
import { AiStar1Outline, RefreshOutline } from "@makeplane/propel/icons";
import { Button } from "@makeplane/propel/components/button";
// hooks
import { useAIStatus } from "@/hooks/use-ai-status";
import { useUserPermissions } from "@/hooks/store/user";
// services
import { WorkspaceService } from "@/services/workspace.service";

const workspaceService = new WorkspaceService();

type TSummaryState =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "result"; summary: string }
  | { kind: "empty" }
  | { kind: "error"; message: string; code?: string };

export const AISummaryWidget = observer(function AISummaryWidget(props: THomeWidgetProps) {
  const { workspaceSlug } = props;
  const { t } = useTranslation();
  const { isLoading: isAIStatusLoading, isAIConfigured } = useAIStatus();
  const { allowPermissions } = useUserPermissions();
  const [state, setState] = useState<TSummaryState>({ kind: "idle" });

  const isMember = allowPermissions(
    [EUserPermissions.ADMIN, EUserPermissions.MEMBER],
    EUserPermissionsLevel.WORKSPACE,
    workspaceSlug.toString()
  );

  const generate = useCallback(async () => {
    setState({ kind: "loading" });
    try {
      const { summary } = await workspaceService.generateWorkspaceAISummary(workspaceSlug.toString());
      setState(summary ? { kind: "result", summary } : { kind: "empty" });
    } catch (error) {
      const caught = error as { error?: string; code?: string };
      setState({ kind: "error", message: caught?.error ?? t("home.ai_summary.failed"), code: caught?.code });
    }
  }, [workspaceSlug, t]);

  // Guard: members only (mirrors the copilot). Render nothing for guests, who
  // do not get the endpoint and must not draw on the shared instance key.
  if (!isMember) return null;

  const notConfigured = !isAIStatusLoading && !isAIConfigured;

  const disabledForProviderReason =
    state.kind === "error" && (state.code === "not_configured" || state.code === "personal_provider_required");

  if (notConfigured || disabledForProviderReason) {
    return (
      <div>
        <div className="mb-3 flex items-center justify-between">
          <div className="text-body-sm-semibold text-tertiary">{t("home.ai_summary.title")}</div>
        </div>
        <div className="flex flex-col gap-2 rounded-lg border border-subtle-1 bg-surface-1 px-4 py-4">
          <p className="text-body-sm-regular text-secondary">{t("home.ai_summary.not_configured")}</p>
          <Link
            to="/settings/profile/ai-providers/"
            className="text-body-sm-medium text-accent-primary hover:underline"
          >
            {t("home.ai_summary.not_configured_action")}
          </Link>
        </div>
      </div>
    );
  }

  return (
    <div>
      <div className="mb-3 flex items-center justify-between">
        <div className="flex items-center gap-1.5 text-body-sm-semibold text-tertiary">
          <AiStar1Outline className="size-4 text-accent-primary" />
          <span>{t("home.ai_summary.title")}</span>
        </div>
        {state.kind === "result" && (
          <Button
            variant="secondary"
            size="sm"
            stretch="auto"
            icon={<RefreshOutline />}
            label={t("home.ai_summary.regenerate")}
            onClick={() => void generate()}
          />
        )}
      </div>

      <div className="rounded-lg border border-subtle-1 bg-surface-1 px-4 py-4">
        {state.kind === "idle" && (
          <div className="flex flex-col gap-3">
            <p className="text-body-sm-regular text-secondary">{t("home.ai_summary.empty")}</p>
            <Button
              variant="primary"
              size="md"
              stretch="auto"
              icon={<AiStar1Outline />}
              label={t("home.ai_summary.summarize")}
              onClick={() => void generate()}
            />
          </div>
        )}

        {state.kind === "loading" && (
          <div className="flex flex-col gap-2">
            <div className="flex items-center gap-1.5 text-caption-sm-regular text-tertiary">
              <span aria-hidden className="inline-block size-1.5 animate-pulse rounded-full bg-accent-primary" />
              <span>{t("home.ai_summary.generating")}</span>
            </div>
            <div className="h-20 animate-pulse rounded bg-layer-2" />
          </div>
        )}

        {state.kind === "result" && (
          <div className="prose-sm max-w-none [&_ol]:list-decimal [&_ol]:pl-4 [&_ul]:list-disc [&_ul]:pl-4">
            <ReactMarkdown>{state.summary}</ReactMarkdown>
          </div>
        )}

        {state.kind === "empty" && (
          <div className="flex flex-col gap-3">
            <p className="text-body-sm-regular text-secondary">{t("home.ai_summary.no_activity")}</p>
            <Button
              variant="secondary"
              size="md"
              stretch="auto"
              icon={<RefreshOutline />}
              label={t("home.ai_summary.regenerate")}
              onClick={() => void generate()}
            />
          </div>
        )}

        {state.kind === "error" && (
          <div className="flex flex-col gap-3">
            <p className="text-body-sm-regular text-danger-primary">{state.message}</p>
            <Button
              variant="secondary"
              size="md"
              stretch="auto"
              icon={<RefreshOutline />}
              label={t("home.ai_summary.retry")}
              onClick={() => void generate()}
            />
          </div>
        )}
      </div>
    </div>
  );
});
