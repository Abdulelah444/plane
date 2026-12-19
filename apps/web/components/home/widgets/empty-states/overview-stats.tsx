/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useTranslation } from "@plane/i18n";
import { EmptyStateCompact } from "@plane/blocks/empty-state";

export function OverviewStatsEmptyState() {
  const { t } = useTranslation();
  return (
    <div className="flex w-full items-center justify-center rounded-lg border border-subtle-1 bg-surface-1 py-6">
      <EmptyStateCompact assetKey="work-item" assetClassName="size-20" title={t("home.overview_stats.empty_state")} />
    </div>
  );
}
