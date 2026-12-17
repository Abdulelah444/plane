/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { TAIHandler } from "@/types";
// local imports
import type { TemplateSectionCollapseState } from "./store";

/** Saved states. ``generating`` is transient UI, so ``status`` is the persistent form. */
export enum ETemplateSectionStatus {
  EMPTY = "empty",
  GENERATING = "generating",
  FILLED = "filled",
  FAILED = "failed",
  EDITED = "edited",
}

export const TEMPLATE_SECTION_STATUS_ATTRIBUTE = "data-status";
export const TEMPLATE_SECTION_MARKER_ATTRIBUTE = "data-template-section";
export const TEMPLATE_ID_ATTRIBUTE = "data-template-id";
export const SECTION_ID_ATTRIBUTE = "data-section-id";

export type TTemplateSectionHandlers = TAIHandler["templateSectionHandlers"];

export type TTemplateSectionStorage = {
  handlers?: TTemplateSectionHandlers;
  /** Shared, reactive per-section collapse state (one per editor). */
  collapseState: TemplateSectionCollapseState;
};

declare module "@tiptap/core" {
  interface Storage {
    templateSection: TTemplateSectionStorage;
  }
}
