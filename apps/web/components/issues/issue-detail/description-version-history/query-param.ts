/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

/** `?descriptionVersion=<id>` is the version a work item's description history is previewing. */
export const ISSUE_DESCRIPTION_VERSION_HISTORY_QUERY_PARAM = "descriptionVersion";

/**
 * Writes one query parameter without a router navigation: a navigation would remount the description
 * editor, and both the picked version and the open/closed state must survive that.
 */
const writeQueryParam = (key: string, value: string | null) => {
  const url = new URL(window.location.href);

  if (value) url.searchParams.set(key, value);
  else url.searchParams.delete(key);

  window.history.pushState(null, "", url.toString());
  window.dispatchEvent(new PopStateEvent("popstate"));
};

/** Sets or clears the previewed version, so a preview can be linked to and survives a reload. */
export const writeDescriptionVersionParam = (versionId: string | null) =>
  writeQueryParam(ISSUE_DESCRIPTION_VERSION_HISTORY_QUERY_PARAM, versionId);

/** `?descriptionHistory=open`: the history is open but no version is picked, so the description still shows. */
export const ISSUE_DESCRIPTION_HISTORY_PANEL_QUERY_PARAM = "descriptionHistory";

export const writeDescriptionHistoryPanelParam = (isOpen: boolean) =>
  writeQueryParam(ISSUE_DESCRIPTION_HISTORY_PANEL_QUERY_PARAM, isOpen ? "open" : null);
