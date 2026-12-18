/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { API_BASE_URL } from "@plane/constants";
import type {
  TVaultActivity,
  TVaultClash,
  TVaultFile,
  TVaultFolder,
  TVaultItemRef,
  TVaultTrash,
  TVaultUploadTicket,
} from "@plane/types";
import { APIService } from "../api.service";

const vaultBase = (workspaceSlug: string, projectId: string) =>
  `/api/workspaces/${workspaceSlug}/projects/${projectId}/vault`;

export type TVaultBatchOperation =
  | { action: "move"; type: "file" | "folder"; id: string; folder_id: string | null }
  | { action: "rename"; type: "file" | "folder"; id: string; name: string }
  | { action: "delete"; type: "file" | "folder"; id: string };

export class VaultService extends APIService {
  constructor(BASE_URL?: string) {
    super(BASE_URL || API_BASE_URL);
  }

  // Folders ----------------------------------------------------------------

  async listFolders(workspaceSlug: string, projectId: string): Promise<TVaultFolder[]> {
    return this.get(`${vaultBase(workspaceSlug, projectId)}/folders/`)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async createFolder(
    workspaceSlug: string,
    projectId: string,
    data: { name: string; parent_id?: string | null }
  ): Promise<TVaultFolder> {
    return this.post(`${vaultBase(workspaceSlug, projectId)}/folders/`, data)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async renameFolder(
    workspaceSlug: string,
    projectId: string,
    folderId: string,
    data: { name?: string; parent_id?: string | null; on_clash?: TVaultClash }
  ): Promise<TVaultFolder> {
    return this.patch(`${vaultBase(workspaceSlug, projectId)}/folders/${folderId}/`, data)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async duplicateFolder(workspaceSlug: string, projectId: string, folderId: string): Promise<TVaultFolder> {
    return this.post(`${vaultBase(workspaceSlug, projectId)}/folders/${folderId}/duplicate/`, {})
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async deleteFolder(workspaceSlug: string, projectId: string, folderId: string): Promise<void> {
    return this.delete(`${vaultBase(workspaceSlug, projectId)}/folders/${folderId}/`)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  // Files ------------------------------------------------------------------

  async listFiles(workspaceSlug: string, projectId: string): Promise<TVaultFile[]> {
    return this.get(`${vaultBase(workspaceSlug, projectId)}/files/`)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  /** Request a presigned upload, then the client posts bytes to storage. */
  async requestUpload(
    workspaceSlug: string,
    projectId: string,
    data: { name: string; type: string; size: number; folder_id?: string | null }
  ): Promise<TVaultUploadTicket> {
    return this.post(`${vaultBase(workspaceSlug, projectId)}/upload/`, data)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  /** Register an uploaded asset as a vault file, resolving a name clash. */
  async registerFile(
    workspaceSlug: string,
    projectId: string,
    data: { name: string; asset_id: string; folder_id?: string | null; on_clash?: TVaultClash }
  ): Promise<TVaultFile | { skipped: true; name: string }> {
    return this.post(`${vaultBase(workspaceSlug, projectId)}/files/`, data)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  /** Mark an asset's bytes as fully uploaded so it becomes downloadable. */
  async confirmUpload(workspaceSlug: string, projectId: string, fileId: string): Promise<TVaultFile> {
    return this.put(`${vaultBase(workspaceSlug, projectId)}/files/${fileId}/`, {})
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async updateFile(
    workspaceSlug: string,
    projectId: string,
    fileId: string,
    data: { name?: string; folder_id?: string | null; on_clash?: TVaultClash }
  ): Promise<TVaultFile> {
    return this.patch(`${vaultBase(workspaceSlug, projectId)}/files/${fileId}/`, data)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async duplicateFile(workspaceSlug: string, projectId: string, fileId: string): Promise<TVaultFile> {
    return this.post(`${vaultBase(workspaceSlug, projectId)}/files/${fileId}/duplicate/`, {})
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async deleteFile(workspaceSlug: string, projectId: string, fileId: string): Promise<void> {
    return this.delete(`${vaultBase(workspaceSlug, projectId)}/files/${fileId}/`)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  // Batch / reorder --------------------------------------------------------

  async batch(
    workspaceSlug: string,
    projectId: string,
    operations: TVaultBatchOperation[],
    onClash: TVaultClash = "error"
  ): Promise<{ moved: number; renamed: number; deleted: number; skipped: number }> {
    return this.post(`${vaultBase(workspaceSlug, projectId)}/batch/`, { operations, on_clash: onClash })
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async reorder(
    workspaceSlug: string,
    projectId: string,
    folderId: string | null,
    folderIds: string[],
    fileIds: string[]
  ): Promise<{ folders: number; files: number }> {
    return this.post(`${vaultBase(workspaceSlug, projectId)}/reorder/`, {
      folder_id: folderId,
      folder_ids: folderIds,
      file_ids: fileIds,
    })
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  // Trash ------------------------------------------------------------------

  async listTrash(workspaceSlug: string, projectId: string): Promise<TVaultTrash> {
    return this.get(`${vaultBase(workspaceSlug, projectId)}/trash/`)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async restoreItems(workspaceSlug: string, projectId: string, items: TVaultItemRef[]): Promise<{ restored: number }> {
    return this.post(`${vaultBase(workspaceSlug, projectId)}/trash/restore/`, { items })
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async deleteForever(
    workspaceSlug: string,
    projectId: string,
    items: TVaultItemRef[]
  ): Promise<{ deleted_forever: number }> {
    return this.post(`${vaultBase(workspaceSlug, projectId)}/trash/delete-forever/`, { items })
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async emptyTrash(workspaceSlug: string, projectId: string): Promise<{ emptied: number }> {
    return this.delete(`${vaultBase(workspaceSlug, projectId)}/trash/`)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  // Activity ---------------------------------------------------------------

  async listActivity(workspaceSlug: string, projectId: string): Promise<TVaultActivity[]> {
    return this.get(`${vaultBase(workspaceSlug, projectId)}/activity/`)
      .then((response) => response?.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  // Download ---------------------------------------------------------------

  downloadUrl(workspaceSlug: string, projectId: string, assetId: string): string {
    return `${this.baseURL}${vaultBase(workspaceSlug, projectId)}/download/${assetId}/`;
  }

  /** POST a list of file ids and receive a zip. */
  downloadZipUrl(workspaceSlug: string, projectId: string): string {
    return `${this.baseURL}${vaultBase(workspaceSlug, projectId)}/download-zip/`;
  }

  /** Inline (displayable) URL for PDF/images/video/audio; HTML/SVG/XML are refused server-side. */
  inlineUrl(workspaceSlug: string, projectId: string, assetId: string): string {
    return `${this.downloadUrl(workspaceSlug, projectId, assetId)}?inline=1`;
  }

  /** Same-origin fetch for a text file's content (HTML, Markdown, JSON, CSV, code). */
  fileContentUrl(workspaceSlug: string, projectId: string, fileId: string): string {
    return `${this.baseURL}${vaultBase(workspaceSlug, projectId)}/files/${fileId}/content/`;
  }

  /**
   * The HTML preview document's own URL. Served as ``text/html`` from the API's
   * origin (cross-origin to the app), so the file's own ``#`` links, hashchange
   * and history work inside the sandboxed frame. A ``blob:`` URL cannot do this.
   */
  documentUrl(workspaceSlug: string, projectId: string, fileId: string): string {
    return `${this.baseURL}${vaultBase(workspaceSlug, projectId)}/files/${fileId}/document/`;
  }

  async fetchContent(
    workspaceSlug: string,
    projectId: string,
    fileId: string
  ): Promise<{ content: string; truncated: boolean }> {
    try {
      const response = await this.get(this.fileContentUrl(workspaceSlug, projectId, fileId), {}, { timeout: 20000 });
      const content = typeof response.data === "string" ? response.data : "";
      return {
        content,
        truncated: String(response.headers?.["x-content-truncated"] ?? "") === "true",
      };
    } catch (error) {
      const caught = error as { response?: { status?: number; data?: unknown }; code?: string; message?: string };
      const status = caught.response?.status ?? 0;
      if (caught.code === "ECONNABORTED") {
        throw { status: 0, message: "The request timed out." };
      }
      const body = caught.response?.data;
      const message =
        typeof body === "object" && body !== null && "error" in body
          ? String((body as { error: unknown }).error)
          : typeof body === "string"
            ? body
            : "The file could not be loaded.";
      throw { status, message };
    }
  }
}
