/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
import { useCallback, useState } from "react";
import { Link } from "react-router";
// plane imports
import { useTranslation } from "@plane/i18n";
import { Menu, MenuContent, MenuItem, MenuTrigger } from "@makeplane/propel/components/menu";
import { SendOutline } from "@makeplane/propel/icons";
import type { TAICopilotToolResult } from "@plane/types";
// hooks
import { useCopilot } from "@/hooks/store/use-copilot";
import { usePlace } from "@/hooks/store/use-place";
import { useProject } from "@/hooks/store/use-project";
import { useRouterParams } from "@/hooks/store/use-router-params";
import { visualKey } from "@/store/place.store";
// local imports
import { type TChatVisualSource, type TPlaceTarget } from "./copilot-visual-place";
import { resolveProjectId } from "./copilot-result-utils";

/**
 * "Place" for a visual in the conversation: into a work item, into a new page,
 * or saved to the Vault.
 *
 * The visual is already drawn — a preview costs nothing — so this menu is the
 * one gesture that writes it. Every target goes through the server's own
 * `insert_visual` proposal, approved at once: placing *is* the approval, and the
 * write is undoable like any other. Nothing here re-implements a write.
 */

type Props = {
  source: TChatVisualSource;
  /** The tool results behind the answer, for the work items it named. */
  results?: TAICopilotToolResult[];
};

/** The work items the answer itself read: the natural place targets. */
function workItemTargets(results: TAICopilotToolResult[] | undefined): { id: string; identifier: string }[] {
  const rows = (results ?? [])
    .flatMap((result) =>
      ["work_items", "issues"].flatMap((key) => (Array.isArray(result.result[key]) ? result.result[key] : []))
    )
    .map((entry) => (entry && typeof entry === "object" ? (entry as Record<string, unknown>) : null))
    .filter((entry): entry is Record<string, unknown> => entry !== null && typeof entry.id === "string");
  const unique = rows.filter((row, index) => rows.findIndex((other) => other.id === row.id) === index);
  return unique.map((row) => ({
    id: String(row.id),
    identifier: String(row.identifier ?? row.name ?? row.id),
  }));
}

export const CopilotVisualPlace = observer(function CopilotVisualPlace(props: Props) {
  const { source, results } = props;
  const { t } = useTranslation();
  const copilot = useCopilot();
  const place = usePlace();
  const projectStore = useProject();
  const { workspaceSlug, projectId: routeProjectId } = useRouterParams();
  const [caption, setCaption] = useState(source.caption ?? "");

  // Where a visual's placement stands is shared state, keyed by the visual itself:
  // the menu's label, progress and notice are read, so two menus for the same
  // visual agree. Subscribed here, so the store's change re-renders the menu.
  const key = visualKey(source);
  const state = place.states[key];
  const busy = Boolean(state?.busy);

  const targets = workItemTargets(results);

  const run = useCallback(
    async (target: TPlaceTarget, identifier?: string) => {
      if (!workspaceSlug || place.states[visualKey(source)]?.busy) return;
      place.set(key, { busy: target, notice: undefined, failed: false });
      // The store records the outcome; the menu only says it is working, so the
      // notice and the error state come from one place (and survive a re-render).
      await copilot.placeVisual(workspaceSlug, { source, target, identifier, caption });
    },
    [workspaceSlug, place, key, copilot, source, caption]
  );

  // A page the answer saved: the notice carries a route, drawn as a real link.
  const notice = state?.notice ?? "";
  const link = /\/([\w-]+)\/projects\/([\w-]+)\/pages\/([\w-]+)/.exec(notice);

  return (
    <span className="flex flex-wrap items-center gap-1.5" data-testid="copilot-visual-place">
      <Menu>
        {/* Propel's MenuTrigger carries no chrome; the styled element is grafted. */}
        <MenuTrigger
          disabled={busy}
          render={
            <button
              type="button"
              className="flex items-center gap-1 rounded-md border border-subtle px-2 py-0.5 text-caption-sm-regular text-secondary hover:bg-layer-2 disabled:opacity-50"
              data-testid="copilot-visual-place-trigger"
            />
          }
        >
          <SendOutline className="size-3.5" />
          {busy ? t("copilot.visual.placing") : t("copilot.visual.place")}
        </MenuTrigger>
        <MenuContent>
          <div className="flex flex-col gap-1 px-2 py-1.5">
            <label className="text-caption-xs-regular text-tertiary" htmlFor={`visual-caption-${key.slice(0, 40)}`}>
              {t("copilot.visual.caption_label")}
            </label>
            <input
              id={`visual-caption-${key.slice(0, 40)}`}
              // The menu's own text entry: typing must never reach a menu's
              // typeahead and move the selection away from the item.
              onKeyDown={(event) => event.stopPropagation()}
              type="text"
              value={caption}
              maxLength={200}
              placeholder={t("copilot.visual.caption_placeholder")}
              className="w-full rounded-sm border border-subtle bg-layer-1 px-1.5 py-1 text-caption-sm-regular text-primary outline-none focus:border-accent-strong"
              onChange={(event) => setCaption(event.target.value)}
            />
          </div>
          {targets.length > 0 ? (
            targets.map((target) => (
              <MenuItem
                key={target.id}
                label={t("copilot.visual.into_work_item", { name: target.identifier })}
                onClick={() => void run("work_item", target.identifier)}
              />
            ))
          ) : (
            <MenuItem label={t("copilot.visual.into_current_work_item")} onClick={() => void run("work_item")} />
          )}
          <MenuItem
            label={t("copilot.visual.into_new_page")}
            disabled={
              !resolveProjectId(
                undefined,
                routeProjectId,
                projectStore.getProjectById,
                projectStore.getProjectByIdentifier
              )
            }
            onClick={() => void run("page")}
          />
          <MenuItem label={t("copilot.visual.save_to_vault")} onClick={() => void run("vault")} />
        </MenuContent>
      </Menu>
      {notice &&
        (link ? (
          <Link
            to={`/${link[1]}/projects/${link[2]}/pages/${link[3]}`}
            className="text-caption-sm-regular text-accent-primary hover:underline"
            data-testid="copilot-visual-place-notice"
          >
            {notice.split(" Open it here.")[0]} · {t("copilot.visual.open_page")}
          </Link>
        ) : (
          <span
            role="status"
            className={
              state?.failed ? "text-caption-sm-regular text-danger-primary" : "text-caption-sm-regular text-tertiary"
            }
            data-testid="copilot-visual-place-notice"
          >
            {notice}
          </span>
        ))}
    </span>
  );
});
