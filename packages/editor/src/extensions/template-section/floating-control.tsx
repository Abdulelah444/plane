/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useSyncExternalStore } from "react";
import type { Editor } from "@tiptap/react";
// plane imports
import { ArrowCollapseOutline, ArrowExpandOutline } from "@makeplane/propel/icons";

type Props = {
  editor: Editor;
};

const NOOP_SUBSCRIBE = () => () => {};

/**
 * Floating "Collapse all" / "Expand all" control for template sections. Rendered
 * once per editor (sibling of the editor content); it reads the shared collapse
 * state from the extension's storage and hides itself when there are no sections.
 *
 * While any section is expanded it offers "Collapse all"; when every section is
 * collapsed it offers "Expand all".
 */
export function TemplateSectionFloatingControl({ editor }: Props) {
  const collapseState = editor.storage.templateSection?.collapseState;

  const total = useSyncExternalStore(collapseState?.subscribe ?? NOOP_SUBSCRIBE, () => collapseState?.getTotal() ?? 0);
  const collapsedCount = useSyncExternalStore(
    collapseState?.subscribe ?? NOOP_SUBSCRIBE,
    () => collapseState?.getCollapsedCount() ?? 0
  );

  if (!collapseState || total === 0) return null;

  const allCollapsed = collapsedCount === total;

  return (
    <div className="pointer-events-none sticky top-3 z-20 mb-2 flex justify-end">
      <button
        type="button"
        className="shadow-sm pointer-events-auto flex items-center gap-1 rounded-sm bg-surface-2 px-2 py-1 text-caption-sm-regular text-primary opacity-70 transition-opacity hover:opacity-100 focus-visible:opacity-100"
        onClick={() => collapseState.setAll(!allCollapsed)}
        aria-label={allCollapsed ? "Expand all sections" : "Collapse all sections"}
      >
        {allCollapsed ? <ArrowExpandOutline className="size-3.5" /> : <ArrowCollapseOutline className="size-3.5" />}
        {allCollapsed ? "Expand all" : "Collapse all"}
      </button>
    </div>
  );
}
