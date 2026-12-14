/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

/**
 * Where a section came from, so the host app can regenerate it with the right
 * document context. Stored on the node because a section can be moved between
 * work items by copy/paste and must still know which template produced it.
 *
 * Values match the backend section-template ``target`` (see
 * ``ProjectAISectionSerializer``), so a template targeted at a work item —
 * whose target is ``task`` — lines up with a task editor.
 */
export enum ESectionLayout {
  TASK = "task",
  MODULE = "module",
  PAGE = "page",
}

export enum ESectionAttributeNames {
  // Serialized as data-* attributes: required by the API sanitizer allowlist.
  KEY = "data-section-key",
  NAME = "data-section-name",
  VERSION = "data-template-version",
  STATUS = "data-status",
  LAYOUT = "data-layout",
}

export enum ESectionStatus {
  GENERATED = "generated",
  STALE = "stale",
  FAILED = "failed",
}

export type TSectionBlockAttributes = Record<ESectionAttributeNames, string>;

export const DEFAULT_SECTION_BLOCK_ATTRIBUTES: TSectionBlockAttributes = {
  [ESectionAttributeNames.KEY]: "",
  [ESectionAttributeNames.NAME]: "",
  [ESectionAttributeNames.VERSION]: "",
  // New sections are "generated"; the view flags them "stale" when the
  // project's prompt no longer matches the stored version.
  [ESectionAttributeNames.STATUS]: ESectionStatus.GENERATED,
  [ESectionAttributeNames.LAYOUT]: ESectionLayout.TASK,
};
