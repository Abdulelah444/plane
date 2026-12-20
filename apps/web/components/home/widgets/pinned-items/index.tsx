/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import { observer } from "mobx-react";
import Link from "next/link";
import { useTranslation } from "@plane/i18n";
import { FileOutline, ModuleOutline, WorkItemsOutline } from "@makeplane/propel/icons";
import type { THomeWidgetProps, TPinnedItem, TPinnedItemFilterKey } from "@plane/types";
import { generateWorkItemLink } from "@plane/utils";
// hooks
import { usePinnedItems } from "@/hooks/use-pinned-items";
// components
import { PinButton } from "@/components/pinned/pin-button";
import { EWidgetKeys, WidgetLoader } from "../loaders";

// filter tabs: one "All" plus one per entity type.
const FILTERS: { key: TPinnedItemFilterKey; i18n_key: string }[] = [
  { key: "all", i18n_key: "home.pinned.filters.all" },
  { key: "vault_document", i18n_key: "home.pinned.filters.vault" },
  { key: "module", i18n_key: "home.pinned.filters.modules" },
  { key: "issue", i18n_key: "home.pinned.filters.work_items" },
];

const ENTITY_ICON: Record<TPinnedItem["entity_type"], React.ReactNode> = {
  vault_document: <FileOutline className="size-4 text-tertiary" />,
  module: <ModuleOutline className="size-4 text-tertiary" />,
  issue: <WorkItemsOutline className="size-4 text-tertiary" />,
};

function buildLink(item: TPinnedItem, workspaceSlug: string): string {
  const projectId = item.entity_data?.project_id ?? item.project_id;
  switch (item.entity_type) {
    case "issue":
      return generateWorkItemLink({
        workspaceSlug,
        projectId,
        issueId: item.entity_identifier,
        projectIdentifier: item.entity_data?.project_identifier,
        sequenceId: item.entity_data?.sequence_id,
      });
    case "module":
      return `/${workspaceSlug}/projects/${projectId}/modules/${item.entity_identifier}`;
    case "vault_document":
      return `/${workspaceSlug}/projects/${projectId}/vault?file=${item.entity_identifier}`;
    default:
      return "#";
  }
}

export const PinnedItemsWidget = observer(function PinnedItemsWidget(props: THomeWidgetProps) {
  const { workspaceSlug } = props;
  // states
  const [filter, setFilter] = useState<TPinnedItemFilterKey>("all");
  const { t } = useTranslation();
  // hooks
  const { items, isLoading } = usePinnedItems(workspaceSlug.toString());

  // derived
  const visibleItems = filter === "all" ? items : items.filter((item) => item.entity_type === filter);

  return (
    <div>
      <div className="mb-3 flex items-center justify-between">
        <div className="text-body-sm-semibold text-tertiary">{t("home.pinned.title")}</div>
      </div>

      <div className="mb-3 flex items-center gap-1">
        {FILTERS.map(({ key, i18n_key }) => (
          <button
            key={key}
            type="button"
            onClick={() => setFilter(key)}
            className={`rounded-md px-2.5 py-1 text-body-xs-medium transition-colors ${
              filter === key ? "bg-layer-1 text-primary" : "text-tertiary hover:text-secondary"
            }`}
          >
            {t(i18n_key)}
          </button>
        ))}
      </div>

      {isLoading ? (
        <WidgetLoader widgetKey={EWidgetKeys.PINNED_ITEMS} />
      ) : visibleItems.length === 0 ? (
        <div className="py-4 text-center text-body-sm-regular text-tertiary">{t("home.pinned.empty")}</div>
      ) : (
        <div className="vertical-scrollbar scrollbar-sm flex max-h-[228px] flex-col overflow-y-auto">
          {visibleItems.map((item) => (
            <PinnedItemRow key={item.id} item={item} workspaceSlug={workspaceSlug.toString()} />
          ))}
        </div>
      )}
    </div>
  );
});

const PinnedItemRow = observer(function PinnedItemRow({
  item,
  workspaceSlug,
}: {
  item: TPinnedItem;
  workspaceSlug: string;
}) {
  const { entity_data } = item;
  const href = buildLink(item, workspaceSlug);
  const projectIdentifier = entity_data?.project_identifier;

  return (
    <div className="group flex min-h-[38px] items-center gap-2 rounded-md px-2 py-1.5 hover:bg-layer-1">
      <Link href={href} className="flex min-w-0 flex-1 items-center gap-2">
        <div className="grid size-5 shrink-0 place-items-center">{ENTITY_ICON[item.entity_type]}</div>
        <div className="min-w-0 flex-1">
          <div className="truncate text-body-sm-medium text-primary">{entity_data?.title}</div>
          <div className="truncate text-caption-xs-regular text-tertiary">
            {projectIdentifier || entity_data?.project_name}
          </div>
        </div>
      </Link>
      <div className="shrink-0 opacity-0 transition-opacity group-focus-within:opacity-100 group-hover:opacity-100">
        <PinButton
          workspaceSlug={workspaceSlug}
          projectId={item.project_id}
          entityType={item.entity_type}
          entityIdentifier={item.entity_identifier}
          size="xs"
        />
      </div>
    </div>
  );
});
