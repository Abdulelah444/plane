/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useTranslation } from "@plane/i18n";
import { cn } from "@plane/utils";

import { COPILOT_MENTION_KIND_ORDER, mentionKey, mentionKindLabelKey, type TCopilotMention } from "./mentions";

type Props = {
  /** Candidate mentions, already filtered and ordered by kind. */
  items: TCopilotMention[];
  /** The highlighted item index over ``items`` (0-based, headers excluded). */
  active: number;
  onSelect: (mention: TCopilotMention) => void;
  onHover: (index: number) => void;
};

/**
 * The Copilot's @-mention picker: a grouped list of work items, pages, modules,
 * cycles, views, projects, people and vault files. It is presentational — the
 * composer owns filtering, ordering, keyboard navigation and focus, and passes
 * the active item in — so its grouping and selection are testable in isolation.
 */
export function MentionPicker(props: Props) {
  const { items, active, onSelect, onHover } = props;
  const { t } = useTranslation();

  // Build header + option rows in the fixed kind order, tracking each option's
  // flat index over ``items`` so the active highlight lines up.
  const rows: { header?: TCopilotMention["kind"]; mention?: TCopilotMention; index: number }[] = [];
  let flat = 0;
  for (const kind of COPILOT_MENTION_KIND_ORDER) {
    const group = items.filter((item) => item.kind === kind);
    if (group.length === 0) continue;
    rows.push({ index: -1, header: kind });
    for (const mention of group) {
      rows.push({ index: flat++, mention });
    }
  }

  return (
    <div
      role="listbox"
      aria-label={t("copilot.composer.mention_label")}
      className="shadow-lg overflow-y-auto rounded-md border border-subtle bg-surface-1 p-1"
    >
      {rows.length === 0 ? (
        <p className="px-2 py-1.5 text-caption-sm-regular text-tertiary" data-testid="copilot-mention-empty">
          {t("copilot.composer.no_results")}
        </p>
      ) : (
        rows.map((row) => {
          if (row.header) {
            return (
              <p key={`header-${row.header}`} className="px-2 pt-2 pb-0.5 text-caption-xs-medium text-tertiary">
                {t(mentionKindLabelKey(row.header))}
              </p>
            );
          }
          const mention = row.mention as TCopilotMention;
          const isActive = row.index === active;
          return (
            <button
              key={mentionKey(mention)}
              type="button"
              role="option"
              aria-selected={isActive}
              data-testid="copilot-mention-option"
              data-mention-kind={mention.kind}
              onClick={() => onSelect(mention)}
              onMouseEnter={() => onHover(row.index)}
              className={cn(
                "flex w-full items-center justify-between gap-2 rounded-md px-2 py-1 text-left text-body-sm-regular",
                isActive ? "bg-layer-2 text-primary" : "text-secondary"
              )}
            >
              <span className="min-w-0 truncate">{mention.title}</span>
              {mention.label && <span className="shrink-0 text-caption-sm-regular text-tertiary">{mention.label}</span>}
            </button>
          );
        })
      )}
    </div>
  );
}
