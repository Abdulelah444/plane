/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useMemo } from "react";
import { observer } from "mobx-react";
// plane imports
import { Avatar } from "@makeplane/propel/components/avatar";
import { Button } from "@makeplane/propel/components/button";
import { useTranslation } from "@plane/i18n";
import type { TDescriptionVersion } from "@plane/types";
import { cn, getFileURL, renderFormattedDate, renderFormattedTime } from "@plane/utils";
// hooks
import { useMember } from "@/hooks/store/use-member";

type Props = {
  activeVersionId: string | null;
  isValidating: boolean;
  onRetry: () => void;
  onVersionClick: (versionId: string | null) => void;
  versions: TDescriptionVersion[] | undefined;
  versionsError: unknown;
};

export type TVersionGroup = {
  key: string;
  label: string;
  versions: TDescriptionVersion[];
};

type TVersionRowProps = {
  isActive: boolean;
  onClick: () => void;
  version?: TDescriptionVersion;
};

const DAY_IN_MS = 24 * 60 * 60 * 1000;

const getStartOfDay = (value: Date | string) => {
  const date = new Date(value);
  date.setHours(0, 0, 0, 0);
  return date;
};

/**
 * Versions grouped by the day they were saved, newest first. Today's group always exists since it holds
 * the "current version" row; today and yesterday read as relative days.
 */
export const groupVersionsByDay = (versions: TDescriptionVersion[], currentLocale: string): TVersionGroup[] => {
  // Intl knows Ukrainian as "uk"; the app stores it as "ua"
  const intlLocale = currentLocale === "ua" ? "uk" : currentLocale;
  const relativeDayFormatter = new Intl.RelativeTimeFormat(intlLocale, { numeric: "auto" });
  const dayFormatter = new Intl.DateTimeFormat(intlLocale, { weekday: "short", day: "numeric", month: "short" });
  const today = getStartOfDay(new Date());

  const getGroupLabel = (day: Date) => {
    const dayOffset = Math.round((day.getTime() - today.getTime()) / DAY_IN_MS);
    return dayOffset === 0 || dayOffset === -1
      ? relativeDayFormatter.format(dayOffset, "day")
      : dayFormatter.format(day);
  };

  const groups = new Map<string, TVersionGroup>([
    [today.toDateString(), { key: today.toDateString(), label: getGroupLabel(today), versions: [] }],
  ]);
  for (const version of versions) {
    const day = getStartOfDay(version.last_saved_at);
    const key = day.toDateString();
    const group = groups.get(key) ?? { key, label: getGroupLabel(day), versions: [] };
    group.versions.push(version);
    groups.set(key, group);
  }
  return Array.from(groups.values());
};

/**
 * The version the arrow buttons move to, in a newest-first list where `null` sits ahead of the newest
 * version. Returns `undefined` when the active version is no longer in the list (nothing to move from) and
 * `null` when moving past the newest version puts the current description back.
 */
export const pickVersionParams = (
  activeVersionId: string | null,
  versionIds: string[],
  direction: "older" | "newer"
): string | null | undefined => {
  const index = versionIds.indexOf(activeVersionId ?? "");
  if (direction === "older") {
    if (activeVersionId === null) return versionIds[0] ?? null;
    if (index < 0) return undefined;
    return index < versionIds.length - 1 ? versionIds[index + 1] : null;
  }
  if (index < 0) return undefined;
  return versionIds[index - 1] ?? null;
};

const VersionRow = observer(function VersionRow(props: TVersionRowProps) {
  const { isActive, onClick, version } = props;
  // store hooks
  const { getUserDetails } = useMember();
  // translation
  const { t } = useTranslation();
  // derived values
  const versionCreator = version ? getUserDetails(version.owned_by) : undefined;

  return (
    <li>
      <button
        type="button"
        onClick={onClick}
        aria-current={isActive ? "true" : undefined}
        className={cn(
          "flex w-full flex-col items-start gap-1 rounded-md p-1.5 text-left transition-colors outline-none",
          {
            "bg-layer-transparent-selected": isActive,
            "hover:bg-layer-transparent-hover": !isActive,
          }
        )}
      >
        <p className="text-body-sm-medium text-primary">
          {version
            ? `${renderFormattedDate(version.last_saved_at)}, ${renderFormattedTime(version.last_saved_at)}`
            : t("issue.description_versions.current_version")}
        </p>
        {version && (
          <span className="flex items-center gap-1">
            <Avatar
              alt={versionCreator?.display_name}
              fallback={versionCreator?.display_name?.[0]?.toUpperCase()}
              size="2xs"
              src={getFileURL(versionCreator?.avatar_url ?? "")}
            />
            <span className="truncate text-caption-sm-regular text-secondary">
              {versionCreator?.display_name ?? t("common.deactivated_user")}
            </span>
          </span>
        )}
      </button>
    </li>
  );
});

/**
 * A work item's saved description versions newest first, grouped by the day they were saved, with the
 * description as it stands today as the newest row. Mirrors the pages' navigation pane history list.
 */
export const IssueDescriptionVersionHistoryList = observer(function IssueDescriptionVersionHistoryList(props: Props) {
  const { activeVersionId, isValidating, onRetry, onVersionClick, versions, versionsError } = props;
  // translation
  const { currentLocale, t } = useTranslation();

  // versions grouped by the day they were saved, newest first
  const versionGroups = useMemo<TVersionGroup[]>(
    () => groupVersionsByDay(versions ?? [], currentLocale),
    [currentLocale, versions]
  );

  if (versionsError)
    return (
      <div className="flex flex-col items-center gap-2 px-2 py-6 text-center">
        <p className="text-caption-md-regular text-secondary">
          {t("issue.description_versions.list_error_description")}
        </p>
        <Button
          variant="ghost"
          size="sm"
          stretch="auto"
          loading={isValidating}
          onClick={onRetry}
          label={t("issue.description_versions.try_again")}
        />
      </div>
    );

  return (
    <div className="space-y-4">
      {versionGroups.map((group, index) => (
        <div key={group.key}>
          <p className="mb-2 text-caption-md-medium text-tertiary first-letter:uppercase">{group.label}</p>
          <ul className="flex flex-col gap-1">
            {index === 0 && <VersionRow isActive={!activeVersionId} onClick={() => onVersionClick(null)} />}
            {group.versions.map((version) => (
              <VersionRow
                key={version.id}
                isActive={activeVersionId === version.id}
                onClick={() => onVersionClick(version.id)}
                version={version}
              />
            ))}
          </ul>
        </div>
      ))}
    </div>
  );
});
