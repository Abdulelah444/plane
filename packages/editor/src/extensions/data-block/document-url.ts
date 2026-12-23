/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { API_BASE_URL } from "@plane/constants";
// local imports
import { vaultFileIdFromRef } from "./sandbox";

/**
 * Where the app renders: the project and workspace the block belongs to.
 *
 * Supplied by the host (the app knows its route). A block without one cannot
 * resolve a Vault reference and says so rather than rendering an empty frame.
 */
export type TDocumentSource = {
  workspaceSlug: string;
  projectId: string;
  /**
   * The referenced file's version (its `updated_at`), so a document replaced in
   * place is not served from cache. Optional: without it the URL is the plain one.
   */
  version?: string;
};

/**
 * The served URL of a Vault HTML document.
 *
 * This is the URL `ProjectVaultHtmlDocumentEndpoint` serves: the document on the
 * API's own origin, as `text/html`, with the storage shim prepended and a CSP
 * whose `frame-ancestors` allows the app. The frame is pointed at it directly.
 *
 * It is deliberately **not** `srcdoc` and **not** a `blob:` URL. A `blob:` frame
 * cannot navigate its own `#fragment`, so a document whose tabs are `#tabs` links
 * would do nothing on click and its `hashchange` would never fire — which is
 * exactly the in-frame navigation an interactive document relies on. A served
 * URL navigates its fragment normally, which is why the Vault preview works.
 *
 * Kept in step with `VaultService.documentUrl` in `packages/services`; the editor
 * does not depend on that package, so the path is written out here from the same
 * constants (the API base and the vault route).
 */
export const vaultDocumentUrl = (source: TDocumentSource, ref: unknown, version?: string | number): string | null => {
  const fileId = vaultFileIdFromRef(ref);
  if (!fileId || !source?.workspaceSlug || !source?.projectId) return null;
  const base = `${API_BASE_URL}/api/workspaces/${source.workspaceSlug}/projects/${source.projectId}/vault`;
  const documentUrl = `${base}/files/${fileId}/document/`;
  // A version makes a replaced file load its new bytes instead of the browser's
  // cached copy; it never changes what is asked for.
  return version === undefined || version === ""
    ? documentUrl
    : `${documentUrl}?v=${encodeURIComponent(String(version))}`;
};
