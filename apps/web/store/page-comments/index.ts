/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { createContext, useContext } from "react";
// types
import type { PageCommentStore } from "./page-comment.store";

export * from "./page-comment.store";

/**
 * One page's comment store, scoped to the page editor.
 *
 * Created with the provider (not in the page store) because the comments belong
 * to whichever page instance is mounted.
 */
const PageCommentContext = createContext<PageCommentStore | null>(null);

export const PageCommentProvider = PageCommentContext.Provider;

export const usePageCommentStore = (): PageCommentStore | null => useContext(PageCommentContext);
