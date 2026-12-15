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
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogHeading,
  DialogMain,
  DialogTitle,
} from "@makeplane/propel/components/dialog";
import {
  ChevronRightOutline,
  DownloadOutline,
  FileOutline,
  FileZipOutline,
  FolderOpenFilled,
  FolderOutline,
} from "@makeplane/propel/icons";
import { setToast } from "@plane/blocks/toast";
import { VaultService } from "@plane/services";
import type { TVaultFile, TVaultFolder } from "@plane/types";
import { cn } from "@plane/utils";
// local imports
import { FilePreview } from "./file-preview";

const vaultService = new VaultService();

type Props = {
  workspaceSlug: string;
  projectId: string;
  canEdit: boolean;
};

const formatSize = (bytes: number): string => {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
};

const formatDate = (iso: string): string => {
  const date = new Date(iso);
  return date.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
};

export const VaultFileManager = observer(function VaultFileManager(props: Props) {
  const { workspaceSlug, projectId, canEdit } = props;
  const { data: folders, mutate: mutateFolders } = useSWR(`VAULT_FOLDERS_${workspaceSlug}_${projectId}`, () =>
    vaultService.listFolders(workspaceSlug, projectId)
  );
  const { data: files, mutate: mutateFiles } = useSWR(`VAULT_FILES_${workspaceSlug}_${projectId}`, () =>
    vaultService.listFiles(workspaceSlug, projectId)
  );

  const folderList = useMemo(() => folders ?? [], [folders]);
  const fileList = useMemo(() => files ?? [], [files]);

  const [currentFolderId, setCurrentFolderId] = useState<string | null>(null);
  const [selectedFile, setSelectedFile] = useState<TVaultFile | null>(null);
  const [isUploading, setIsUploading] = useState(false);
  const [moveTarget, setMoveTarget] = useState<TVaultFile | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  // Children of the current folder.
  const childFolders = useMemo(
    () => folderList.filter((folder) => folder.parent_id === currentFolderId),
    [folderList, currentFolderId]
  );
  const childFiles = useMemo(
    () => fileList.filter((file) => file.folder_id === currentFolderId),
    [fileList, currentFolderId]
  );

  // Breadcrumb chain from the current folder up to the root.
  const crumbs = useMemo(() => {
    const chain: TVaultFolder[] = [];
    let id = currentFolderId;
    const guard = new Set<string>();
    while (id && !guard.has(id)) {
      guard.add(id);
      const folder = folderList.find((candidate) => candidate.id === id);
      if (!folder) break;
      chain.unshift(folder);
      id = folder.parent_id;
    }
    return chain;
  }, [currentFolderId, folderList]);

  // Nested children map for the left tree.
  const childrenOf = useMemo(() => {
    const map = new Map<string | null, TVaultFolder[]>();
    for (const folder of folderList) {
      const key = folder.parent_id;
      map.set(key, [...(map.get(key) ?? []), folder]);
    }
    return map;
  }, [folderList]);

  const createFolder = async () => {
    const name = window.prompt("Folder name");
    if (!name || !name.trim()) return;
    await vaultService.createFolder(workspaceSlug, projectId, { name: name.trim(), parent_id: currentFolderId });
    void mutateFolders();
  };

  const uploadFile = async (file: File) => {
    if (!file) return;
    setIsUploading(true);
    try {
      const ticket = await vaultService.requestUpload(workspaceSlug, projectId, {
        name: file.name,
        type: file.type || "application/octet-stream",
        size: file.size,
        folder_id: currentFolderId,
      });
      const upload = ticket.upload_data as { url?: string; fields?: Record<string, string> };
      if (upload?.url && upload?.fields) {
        const form = new FormData();
        for (const [key, value] of Object.entries(upload.fields)) form.append(key, value);
        form.append("file", file, file.name);
        await fetch(upload.url, { method: "POST", body: form });
      }
      const registered = await vaultService.registerFile(workspaceSlug, projectId, {
        name: file.name,
        asset_id: ticket.asset_id,
        folder_id: currentFolderId,
      });
      await vaultService.confirmUpload(workspaceSlug, projectId, registered.id);
      void mutateFiles();
    } catch (caught) {
      const message =
        typeof caught === "object" && caught && "error" in caught
          ? String((caught as { error: unknown }).error)
          : "Upload failed.";
      setToast({ type: "error", title: "Upload failed", message });
    } finally {
      setIsUploading(false);
    }
  };

  const renameFolder = async (folder: TVaultFolder) => {
    const name = window.prompt("Rename folder", folder.name);
    if (!name || !name.trim()) return;
    await vaultService.renameFolder(workspaceSlug, projectId, folder.id, { name: name.trim() });
    void mutateFolders();
  };

  const deleteFolder = async (folder: TVaultFolder) => {
    // Count live descendants for a clear confirm.
    const descendants = folderList.filter((candidate) => {
      let id: string | null = candidate.parent_id;
      const seen = new Set<string>();
      while (id && !seen.has(id)) {
        seen.add(id);
        if (id === folder.id) return true;
        id = folderList.find((f) => f.id === id)?.parent_id ?? null;
      }
      return false;
    }).length;
    const fileCount = fileList.filter((file) => file.folder_id === folder.id).length;
    if (!window.confirm(`Delete “${folder.name}” and its ${descendants} subfolder(s) and ${fileCount} file(s)?`))
      return;
    await vaultService.deleteFolder(workspaceSlug, projectId, folder.id);
    if (currentFolderId === folder.id) setCurrentFolderId(folder.parent_id);
    void mutateFolders();
    void mutateFiles();
  };

  const renameFile = async (file: TVaultFile) => {
    const name = window.prompt("Rename file", file.name);
    if (!name || !name.trim()) return;
    await vaultService.updateFile(workspaceSlug, projectId, file.id, { name: name.trim() });
    void mutateFiles();
  };

  const deleteFile = async (file: TVaultFile) => {
    if (!window.confirm(`Delete “${file.name}”?`)) return;
    await vaultService.deleteFile(workspaceSlug, projectId, file.id);
    if (selectedFile?.id === file.id) setSelectedFile(null);
    void mutateFiles();
  };

  const commitMove = async (targetFolderId: string | null) => {
    if (!moveTarget) return;
    await vaultService.updateFile(workspaceSlug, projectId, moveTarget.id, { folder_id: targetFolderId });
    setMoveTarget(null);
    if (selectedFile?.id === moveTarget.id) setSelectedFile(null);
    void mutateFiles();
  };

  const renderTreeFolder = (folder: TVaultFolder, depth: number) => (
    <div key={folder.id}>
      <button
        type="button"
        className={cn(
          "flex w-full items-center gap-1 truncate rounded-sm px-2 py-1 text-left text-caption-sm-regular text-secondary hover:bg-layer-1",
          currentFolderId === folder.id && "bg-layer-1 text-primary"
        )}
        style={{ paddingLeft: `${depth * 14 + 8}px` }}
        onClick={() => {
          setCurrentFolderId(folder.id);
          setSelectedFile(null);
        }}
      >
        {currentFolderId === folder.id ? (
          <FolderOpenFilled className="size-4 shrink-0 text-accent-primary" />
        ) : (
          <FolderOutline className="size-4 shrink-0" />
        )}
        <span className="min-w-0 truncate">{folder.name}</span>
      </button>
      {(childrenOf.get(folder.id) ?? []).map((child) => renderTreeFolder(child, depth + 1))}
    </div>
  );

  return (
    <div className="flex h-full min-h-0">
      {/* Left folder tree */}
      <aside className="flex w-56 shrink-0 flex-col gap-1 overflow-y-auto border-r border-subtle p-2">
        <button
          type="button"
          className={cn(
            "flex w-full items-center gap-1 rounded-sm px-2 py-1 text-left text-caption-sm-regular hover:bg-layer-1",
            currentFolderId === null && "bg-layer-1 text-primary"
          )}
          onClick={() => {
            setCurrentFolderId(null);
            setSelectedFile(null);
          }}
        >
          <FolderOpenFilled className={cn("size-4 shrink-0", currentFolderId === null ? "text-accent-primary" : "")} />
          <span>Vault root</span>
        </button>
        {(childrenOf.get(null) ?? []).map((folder) => renderTreeFolder(folder, 0))}
      </aside>

      {/* Main pane */}
      <div className="flex min-w-0 grow flex-col">
        {/* Breadcrumbs + toolbar */}
        <div className="flex items-center justify-between gap-2 border-b border-subtle px-4 py-2">
          <div className="flex min-w-0 items-center gap-0.5 text-body-sm-regular">
            <button
              type="button"
              className="shrink-0 rounded-sm px-1 py-0.5 text-secondary hover:bg-layer-1"
              onClick={() => {
                setCurrentFolderId(null);
                setSelectedFile(null);
              }}
            >
              Vault
            </button>
            {crumbs.map((folder) => (
              <span key={folder.id} className="flex min-w-0 items-center gap-0.5">
                <ChevronRightOutline className="size-4 shrink-0 text-tertiary" />
                <button
                  type="button"
                  className="min-w-0 truncate rounded-sm px-1 py-0.5 text-secondary hover:bg-layer-1"
                  onClick={() => {
                    setCurrentFolderId(folder.id);
                    setSelectedFile(null);
                  }}
                >
                  {folder.name}
                </button>
              </span>
            ))}
          </div>

          {canEdit && (
            <div className="flex shrink-0 items-center gap-2">
              <Button
                variant="secondary"
                size="md"
                stretch="auto"
                label="New folder"
                onClick={() => void createFolder()}
              />
              <Button
                variant="primary"
                size="md"
                stretch="auto"
                label={isUploading ? "Uploading…" : "Upload"}
                loading={isUploading}
                onClick={() => fileInputRef.current?.click()}
              />
              <input
                ref={fileInputRef}
                type="file"
                multiple
                className="hidden"
                onChange={(e) => {
                  const picked = Array.from(e.target.files ?? []);
                  void Promise.all(picked.map((file) => uploadFile(file))).then(() => {
                    e.target.value = "";
                    return undefined;
                  });
                }}
              />
            </div>
          )}
        </div>

        {/* List */}
        <div className="min-h-0 grow overflow-y-auto px-4 py-3">
          <section className="flex flex-col gap-1">
            <h3 className="px-2 text-caption-sm-regular text-tertiary">Folders</h3>
            {childFolders.length === 0 ? (
              <p className="px-2 text-caption-sm-regular text-tertiary">No folders here.</p>
            ) : (
              childFolders.map((folder) => (
                <div key={folder.id} className="group flex items-center gap-2 rounded-md px-2 py-1.5 hover:bg-layer-1">
                  <button
                    type="button"
                    className="flex min-w-0 flex-1 items-center gap-2 text-left"
                    onClick={() => {
                      setCurrentFolderId(folder.id);
                      setSelectedFile(null);
                    }}
                  >
                    <FolderOutline className="size-4 shrink-0 text-accent-primary" />
                    <span className="min-w-0 truncate text-body-sm-regular text-primary">{folder.name}</span>
                  </button>
                  {canEdit && (
                    <span className="hidden shrink-0 items-center gap-0.5 group-hover:flex">
                      <button
                        type="button"
                        className="rounded-sm px-1.5 py-0.5 text-caption-sm-regular text-tertiary hover:text-primary"
                        onClick={() => void renameFolder(folder)}
                      >
                        Rename
                      </button>
                      <button
                        type="button"
                        className="rounded-sm px-1.5 py-0.5 text-caption-sm-regular text-tertiary hover:text-danger-primary"
                        onClick={() => void deleteFolder(folder)}
                      >
                        Delete
                      </button>
                    </span>
                  )}
                </div>
              ))
            )}
          </section>

          <section className="mt-4 flex flex-col gap-1">
            <h3 className="px-2 text-caption-sm-regular text-tertiary">Files</h3>
            {childFiles.length === 0 ? (
              <p className="px-2 text-caption-sm-regular text-tertiary">
                No files here. Use Upload to add one to this folder.
              </p>
            ) : (
              childFiles.map((file) => (
                <div key={file.id} className="group flex items-center gap-2 rounded-md px-2 py-1.5 hover:bg-layer-1">
                  <button
                    type="button"
                    className="flex min-w-0 flex-1 items-center gap-2 text-left"
                    onClick={() => setSelectedFile(selectedFile?.id === file.id ? null : file)}
                  >
                    {file.name.toLowerCase().endsWith(".zip") ? (
                      <FileZipOutline className="size-4 shrink-0 text-tertiary" />
                    ) : (
                      <FileOutline className="size-4 shrink-0 text-tertiary" />
                    )}
                    <span className="min-w-0 truncate text-body-sm-regular text-primary">{file.name}</span>
                    <span className="ml-auto shrink-0 text-caption-sm-regular text-tertiary">
                      {formatSize(file.size)}
                    </span>
                    <span className="hidden shrink-0 text-caption-sm-regular text-tertiary sm:inline">
                      {formatDate(file.created_at)}
                    </span>
                  </button>
                  {canEdit && (
                    <span className="hidden shrink-0 items-center gap-0.5 group-hover:flex">
                      <a
                        className="rounded-sm px-1.5 py-0.5 text-caption-sm-regular text-tertiary hover:text-primary"
                        href={vaultService.downloadUrl(workspaceSlug, projectId, file.asset_uuid)}
                        title="Download"
                      >
                        <DownloadOutline className="size-4" />
                      </a>
                      <button
                        type="button"
                        className="rounded-sm px-1.5 py-0.5 text-caption-sm-regular text-tertiary hover:text-primary"
                        onClick={() => void renameFile(file)}
                      >
                        Rename
                      </button>
                      <button
                        type="button"
                        className="rounded-sm px-1.5 py-0.5 text-caption-sm-regular text-tertiary hover:text-primary"
                        onClick={() => setMoveTarget(file)}
                      >
                        Move
                      </button>
                      <button
                        type="button"
                        className="rounded-sm px-1.5 py-0.5 text-caption-sm-regular text-tertiary hover:text-danger-primary"
                        onClick={() => void deleteFile(file)}
                      >
                        Delete
                      </button>
                    </span>
                  )}
                </div>
              ))
            )}
          </section>
        </div>
      </div>

      {/* Preview panel */}
      {selectedFile && (
        <aside className="flex w-96 shrink-0 flex-col overflow-y-auto border-l border-subtle bg-surface-1 p-3">
          <div className="mb-2 flex items-center justify-between gap-2">
            <span className="truncate text-body-sm-medium text-primary">{selectedFile.name}</span>
            <button
              type="button"
              className="rounded-sm px-1.5 py-0.5 text-caption-sm-regular text-tertiary hover:text-primary"
              onClick={() => setSelectedFile(null)}
            >
              Close
            </button>
          </div>
          <FilePreview file={selectedFile} workspaceSlug={workspaceSlug} projectId={projectId} />
        </aside>
      )}

      {/* Move-to dialog */}
      <Dialog
        open={moveTarget !== null}
        onOpenChange={(open) => {
          if (!open) setMoveTarget(null);
        }}
      >
        <DialogContent size="md">
          <DialogMain>
            <DialogHeader>
              <DialogHeading>
                <DialogTitle>Move “{moveTarget?.name}”</DialogTitle>
              </DialogHeading>
            </DialogHeader>
            <div className="flex max-h-72 flex-col gap-1 overflow-y-auto px-4 pb-4">
              <button
                type="button"
                className="flex items-center gap-2 rounded-md px-2 py-1.5 text-left text-body-sm-regular text-secondary hover:bg-layer-1"
                onClick={() => void commitMove(null)}
              >
                <FolderOpenFilled className="size-4 text-accent-primary" /> Vault root
              </button>
              {folderList
                .filter((folder) => folder.id !== moveTarget?.folder_id)
                .map((folder) => (
                  <button
                    key={folder.id}
                    type="button"
                    className="flex items-center gap-2 rounded-md px-2 py-1.5 text-left text-body-sm-regular text-secondary hover:bg-layer-1"
                    onClick={() => void commitMove(folder.id)}
                  >
                    <FolderOutline className="size-4 text-accent-primary" /> {folder.name}
                  </button>
                ))}
            </div>
          </DialogMain>
        </DialogContent>
      </Dialog>
    </div>
  );
});
