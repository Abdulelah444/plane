/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
import { useParams } from "next/navigation";
import { AnalyticsOutline } from "@makeplane/propel/icons";
// plane imports
import { useTranslation } from "@plane/i18n";
import { Breadcrumbs } from "@plane/blocks/breadcrumb";
import { Header } from "@plane/blocks/layout";
// components
import { AskCopilotButton } from "@/components/copilot/ask-copilot-button";
import { BreadcrumbLink } from "@/components/common/breadcrumb-link";
// hooks
import { usePlatformOS } from "@/hooks/use-platform-os";

export const WorkspaceAnalyticsHeader = observer(function WorkspaceAnalyticsHeader() {
  const { t } = useTranslation();
  // router
  const { tabId } = useParams();
  const { isMobile } = usePlatformOS();

  return (
    <Header>
      <Header.LeftItem>
        <Breadcrumbs>
          <Breadcrumbs.Item
            component={
              <BreadcrumbLink
                label={t("workspace_analytics.label")}
                icon={<AnalyticsOutline className="h-4 w-4 text-tertiary" />}
              />
            }
          />
        </Breadcrumbs>
      </Header.LeftItem>
      <Header.RightItem>
        {/* The analytics screen registers its tab as a copilot context layer, so
            the button asks about what this tab is showing. */}
        <AskCopilotButton
          suggestedPrompt={`Summarize what this analytics screen (${tabId ?? "an analytics tab"}) is showing me.`}
          showTooltip={!isMobile}
        />
      </Header.RightItem>
    </Header>
  );
});
