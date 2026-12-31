/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

/**
 * When a project page is shown embedded inside a module's Page tab, the page's
 * header actions gain module-specific behavior: "Unlink from this module" and a
 * delete that first unlinks the module, and that warns which linked modules
 * lose the page. This carries that context through the shared page header.
 */
export type TModulePageContext = {
  workspaceSlug: string;
  projectId: string;
  moduleId: string;
};
