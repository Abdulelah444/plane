/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { TCopilotVisual } from "@plane/types";

/**
 * The place menu's write path, as `@plane/editor` sees it.
 *
 * A visual shown in the editor (an HTML block's preview, say) can be placed in a
 * work item from there, but the write belongs to the app: it knows the issue
 * store, the project and the copilot's own proposal flow. So the editor accepts
 * this small port instead of importing any of that. The app supplies one (see
 * `apps/web/lib/visual-place-port.ts`); a surface with no port simply offers no
 * Place action.
 */
export interface IPlaceIssueStore {
  /** Write one work item's description — the app's own store, never a second path. */
  updateIssue: (
    workspaceSlug: string,
    projectId: string,
    issueId: string,
    data: { description_html?: string }
  ) => Promise<unknown>;
  /** The loaded copy of a work item, by its identifier (``PROJ-12``). */
  getIssueByIdentifier?: (identifier: string) => { id: string; description_html?: string } | undefined;
}

/** Where a visual goes when it is placed from a preview. */
export type TPlaceSourceTarget = "work_item" | "page" | "vault";

export type TPlaceSourceResult = { ok: true; message?: string } | { ok: false; error: string };

export interface IVisualPlacePort {
  /**
   * Place one visual: into a work item's description, a new page, or the Vault.
   * Placing *is* the approval; the write is undoable like any copilot change.
   */
  place: (args: {
    /** The visual itself, exactly as `insert_visual` takes it. */
    source: TCopilotVisual;
    target: TPlaceSourceTarget;
    /** `work_item`: the work item's identifier (``PROJ-12``). */
    identifier?: string;
    caption?: string;
    /** `work_item`: the issue store to write through (the host's own). */
    issueStore?: IPlaceIssueStore;
  }) => Promise<TPlaceSourceResult>;
}
