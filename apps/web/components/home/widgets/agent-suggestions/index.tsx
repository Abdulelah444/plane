/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
import useSWR from "swr";
// plane imports
import { InboxOutline } from "@makeplane/propel/icons";
import { EmptyStateCompact } from "@plane/blocks/empty-state";
import { useTranslation } from "@plane/i18n";
import { AICopilotService } from "@plane/services";
import type { THomeWidgetProps } from "@plane/types";
import { calculateTimeAgo } from "@plane/utils";
// hooks
import { useCopilot } from "@/hooks/store/use-copilot";
// local
import { EWidgetKeys, WidgetLoader } from "../loaders";

const suggestionService = new AICopilotService();

/**
 * The home page's agent suggestion widget: the open suggestions agents have
 * posted, newest first, with a one-click "See all" into the Copilot panel's
 * Suggestions tab.
 *
 * It only reads: deciding a suggestion needs its diff and the approval policy,
 * which the panel shows. Clicking a row opens the panel's inbox, so the home
 * widget is the nudge and the inbox is where the work happens.
 */
export const AgentSuggestionsWidget = observer(function AgentSuggestionsWidget(props: THomeWidgetProps) {
  const { workspaceSlug } = props;
  const slug = workspaceSlug.toString();
  const { t } = useTranslation();
  const { loadSuggestionCount } = useCopilot();

  const { data, isLoading } = useSWR(
    slug ? `COPILOT_SUGGESTIONS_WIDGET_${slug}` : null,
    slug ? () => suggestionService.getCopilotSuggestions(slug, { status: "open", page_size: 5 }) : null,
    { revalidateOnFocus: true, revalidateOnReconnect: true }
  );

  if (isLoading && !data) return <WidgetLoader widgetKey={EWidgetKeys.AGENT_SUGGESTIONS} />;

  const suggestions = data?.suggestions ?? [];
  const canApprove = Boolean(data?.permissions?.can_approve);
  const total = data?.total ?? 0;

  return (
    <div data-testid="agent-suggestions-widget">
      <div className="mb-3 flex items-center justify-between gap-2">
        <div className="text-body-sm-semibold text-tertiary">{t("copilot.home.title")}</div>
        {total > 0 && (
          <button
            type="button"
            className="text-caption-sm-medium text-accent-primary hover:underline"
            onClick={() => {
              void loadSuggestionCount(slug);
              window.dispatchEvent(new CustomEvent("plane:copilot-open-suggestions"));
            }}
            data-testid="agent-suggestions-see-all"
          >
            {t("copilot.home.see_all")}
          </button>
        )}
      </div>

      {suggestions.length === 0 ? (
        <EmptyStateCompact title={t("copilot.home.empty")} assetKey="widget" />
      ) : (
        <div className="flex flex-col">
          {suggestions.map((suggestion) => (
            <button
              key={suggestion.id}
              type="button"
              onClick={() => {
                window.dispatchEvent(new CustomEvent("plane:copilot-open-suggestions"));
              }}
              className="flex items-start gap-2 rounded-sm px-2 py-1.5 text-left hover:bg-layer-1"
              data-testid="agent-suggestion-row"
            >
              <InboxOutline className="mt-0.5 size-3.5 shrink-0 text-tertiary" />
              <span className="flex min-w-0 flex-col">
                <span className="truncate text-body-sm-medium text-primary">{suggestion.description}</span>
                <span className="truncate text-caption-sm-regular text-tertiary">
                  {suggestion.rule?.name}
                  {" · "}
                  {calculateTimeAgo(suggestion.created_at)}
                  {!canApprove && suggestion.can_decide === false ? ` · ${t("copilot.home.waiting_for_admin")}` : ""}
                </span>
              </span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
});
