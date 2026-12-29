/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useSearchParams } from "next/navigation";

export type TModuleTab = "work_items" | "page";

export const MODULE_TAB_QUERY_PARAM = "tab";

/** The module screen tab comes from the URL: `?tab=page`, anything else is Work items. */
export const getModuleTab = (tab: string | null | undefined): TModuleTab => (tab === "page" ? "page" : "work_items");

export const useModuleTab = (): TModuleTab => {
  const searchParams = useSearchParams();
  return getModuleTab(searchParams.get(MODULE_TAB_QUERY_PARAM));
};
