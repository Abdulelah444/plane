/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useMemo, useRef, useState } from "react";
import { observer } from "mobx-react";
import useSWR from "swr";
// plane imports
import { Button } from "@makeplane/propel/components/button";
import { InputField } from "@makeplane/propel/components/input-field";
import { setToast } from "@plane/blocks/toast";
import { VaultService } from "@plane/services";
import type { TVaultFile, TVaultFolder } from "@plane/types";
import { cn } from "@plane/utils";
// components
import { PageHead } from "@/components/core/page-title";

const vaultService = new VaultService();

const formatSize = (bytes: number): string => {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
};

type Props = {
  workspaceSlug: string;
  projectId: string;
  canEdit: boolean;
};

export const ProjectVault = observer(function ProjectVault(props: Props) {
  const { workspaceSlug, projectId, canEdit } = props;
  const foldersKey = `VAULT_FOLDERS_${workspaceSlug}_${projectId}`;
  const filesKey = `VAULT_FILES_${workspaceSlug}_${projectId}`;
  const { data: folders, mutate: mutateFolders } = useSWR(foldersKey, () =>
    vaultService.listFolders(workspaceSlug, projectId)
  );
  const { data: files, mutate: mutateFiles } = useSWR(filesKey, () => vaultService.listFiles(workspaceSlug, projectId));

  const [newFolderName, setNewFolderName] = useState("");
  const [dragging, setDragging] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const folderList = useMemo(() => folders ?? [], [folders]);
  const fileList = useMemo(() => files ?? [], [files]);

  const childrenOf = useMemo(() => {
    const map = new Map<string | null, TVaultFolder[]>();
    for (const folder of folderList) {
      const key = folder.parent_id;
      map.set(key, [...(map.get(key) ?? []), folder]);
    }
    return map;
  }, [folderList]);

  const handleCreateFolder = async () => {
    if (!newFolderName.trim()) return;
    try {
      await vaultService.createFolder(workspaceSlug, projectId, { name: newFolderName.trim() });
      setNewFolderName("");
      void mutateFolders();
    } catch (caught) {
      const message =
        typeof caught === "object" && caught && "error" in caught
          ? String((caught as { error: unknown }).error)
          : "Could not create folder.";
      setToast({ type: "error", title: "Error", message });
    }
  };

  const handleDeleteFolder = async (folder: TVaultFolder) => {
    if (!window.confirm(`Delete “${folder.name}” and everything inside it?`)) return;
    try {
      await vaultService.deleteFolder(workspaceSlug, projectId, folder.id);
      void mutateFolders();
      void mutateFiles();
    } catch {
      setToast({ type: "error", title: "Error", message: "Could not delete folder." });
    }
  };

  const handleDeleteFile = async (file: TVaultFile) => {
    if (!window.confirm(`Delete “${file.name}”?`)) return;
    try {
      await vaultService.deleteFile(workspaceSlug, projectId, file.id);
      void mutateFiles();
    } catch {
      setToast({ type: "error", title: "Error", message: "Could not delete file." });
    }
  };

  const uploadFile = async (file: File) => {
    try {
      // 1. Ask the backend for a presigned upload.
      const ticket = await vaultService.requestUpload(workspaceSlug, projectId, {
        name: file.name,
        type: file.type || "application/octet-stream",
        size: file.size,
      });

      // 2. Upload the bytes to storage. The presigned POST is an S3-style
      //    multipart form; the backend returns url + fields.
      const upload = ticket.upload_data as { url?: string; fields?: Record<string, string> };
      if (upload?.url && upload?.fields) {
        const form = new FormData();
        for (const [key, value] of Object.entries(upload.fields)) form.append(key, value);
        form.append("file", file, file.name);
        await fetch(upload.url, { method: "POST", body: form });
      }

      // 3. Register the asset as a vault file, then mark it uploaded.
      const registered = await vaultService.registerFile(workspaceSlug, projectId, {
        name: file.name,
        asset_id: ticket.asset_id,
      });
      await vaultService.confirmUpload(workspaceSlug, projectId, registered.id);
      void mutateFiles();
      setToast({ type: "success", title: "Uploaded", message: `${file.name} is ready.` });
    } catch (caught) {
      const message =
        typeof caught === "object" && caught && "error" in caught
          ? String((caught as { error: unknown }).error)
          : "Upload failed. Check storage configuration.";
      setToast({ type: "error", title: "Error", message });
    }
  };

  const renderFolders = (parentId: string | null, depth: number) =>
    (childrenOf.get(parentId) ?? []).map((folder) => (
      <div key={folder.id}>
        <div
          className="flex items-center justify-between gap-2 rounded-sm px-2 py-1.5 hover:bg-layer-1"
          style={{ paddingLeft: `${depth * 16 + 8}px` }}
        >
          <span className="truncate text-body-sm-regular text-primary">{folder.name}</span>
          {canEdit && (
            <button
              type="button"
              className="shrink-0 text-caption-sm-regular text-tertiary hover:text-danger-primary"
              onClick={() => handleDeleteFolder(folder)}
            >
              Delete
            </button>
          )}
        </div>
        {renderFolders(folder.id, depth + 1)}
      </div>
    ));

  const renderFileRow = (file: TVaultFile) => (
    <div key={file.id} className="flex items-center justify-between gap-3 rounded-sm px-2 py-1.5 hover:bg-layer-1">
      <span className="min-w-0 truncate text-body-sm-regular text-primary">{file.name}</span>
      <span className="shrink-0 text-caption-sm-regular text-tertiary">{formatSize(file.size)}</span>
      <div className="flex shrink-0 items-center gap-2">
        <a
          href={vaultService.downloadUrl(workspaceSlug, projectId, file.asset_uuid)}
          className="text-caption-sm-regular text-accent-primary hover:underline"
        >
          Download
        </a>
        {canEdit && (
          <button
            type="button"
            className="text-caption-sm-regular text-tertiary hover:text-danger-primary"
            onClick={() => handleDeleteFile(file)}
          >
            Delete
          </button>
        )}
      </div>
    </div>
  );

  return (
    <div className="flex size-full flex-col gap-6 p-4">
      <PageHead title="Vault" />

      <div className="flex items-center justify-between gap-4">
        <div className="flex flex-col">
          <h2 className="text-h5-medium text-primary">Vault</h2>
          <p className="text-body-sm-regular text-tertiary">Files and folders shared with everyone in this project.</p>
        </div>
        {canEdit && (
          <Button
            variant="primary"
            size="md"
            stretch="auto"
            label="Upload file"
            onClick={() => fileInputRef.current?.click()}
          />
        )}
      </div>

      <input
        ref={fileInputRef}
        type="file"
        className="hidden"
        multiple
        onChange={(e) => {
          const picked = Array.from(e.target.files ?? []);
          Promise.all(picked.map((file) => uploadFile(file))).then(() => {
            e.target.value = "";
            return undefined;
          });
        }}
      />

      <div
        className={cn(
          "flex flex-col gap-2 rounded-md border border-dashed p-3",
          dragging ? "border-accent-strong bg-accent-subtle/40" : "border-subtle"
        )}
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          const dropped = Array.from(e.dataTransfer.files ?? []);
          void Promise.all(dropped.map((file) => uploadFile(file)));
        }}
      >
        <span className="text-caption-sm-regular text-tertiary">Drop files here, or use the upload button.</span>
      </div>

      <div className="grid grid-cols-1 gap-6 md:grid-cols-2">
        <section className="flex flex-col gap-2">
          <h3 className="text-body-sm-medium text-secondary">Folders</h3>
          {canEdit && (
            <div className="flex items-center gap-2">
              <InputField
                placeholder="New folder…"
                value={newFolderName}
                onChange={(e) => setNewFolderName(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") void handleCreateFolder();
                }}
                orientation="vertical"
                size="md"
              />
              <Button
                variant="secondary"
                size="md"
                stretch="auto"
                label="Add"
                onClick={() => void handleCreateFolder()}
              />
            </div>
          )}
          {folderList.length === 0 ? (
            <p className="text-body-sm-regular text-tertiary">No folders yet.</p>
          ) : (
            <div className="flex flex-col divide-y divide-subtle rounded-md border border-subtle">
              {renderFolders(null, 0)}
            </div>
          )}
        </section>

        <section className="flex flex-col gap-2">
          <h3 className="text-body-sm-medium text-secondary">Files ({fileList.length})</h3>
          {fileList.length === 0 ? (
            <p className="text-body-sm-regular text-tertiary">No files yet.</p>
          ) : (
            <div className="flex flex-col divide-y divide-subtle rounded-md border border-subtle">
              {fileList.map(renderFileRow)}
            </div>
          )}
        </section>
      </div>
    </div>
  );
});
