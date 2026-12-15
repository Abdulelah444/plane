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
  ChevronDownOutline,
  ChevronRightOutline,
  CloseOutline,
  DownloadOutline,
  FileOutline,
  FileZipOutline,
  FolderFilled,
  FolderOpenFilled,
  FolderOutline,
  MenuOutline,
  SearchOutline,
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

const formatDate = (iso: string): string =>
  new Date(iso).toLocaleDateString(undefined, { month: "short", day: "numeric" });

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
  const [query, setQuery] = useState("");
  const [isUploading, setIsUploading] = useState(false);
  const [moveTarget, setMoveTarget] = useState<TVaultFile | null>(null);
  const [treeOpen, setTreeOpen] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  // Derived: children of the current folder.
  const children = useMemo(() => {
    const q = query.trim().toLowerCase();
    const childFolders = folderList.filter((folder) => {
      if (folder.parent_id !== currentFolderId) return false;
      return !q || folder.name.toLowerCase().includes(q);
    });
    const childFiles = fileList.filter((file) => {
      if (file.folder_id !== currentFolderId) return false;
      return !q || file.name.toLowerCase().includes(q);
    });
    return { childFolders, childFiles };
  }, [folderList, fileList, currentFolderId, query]);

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

  // Direct item count per folder (for card badges).
  const itemCounts = useMemo(() => {
    const counts = new Map<string, number>();
    for (const folder of folderList) {
      if (folder.parent_id) counts.set(folder.parent_id, (counts.get(folder.parent_id) ?? 0) + 1);
    }
    for (const file of fileList) {
      if (file.folder_id) counts.set(file.folder_id, (counts.get(file.folder_id) ?? 0) + 1);
    }
    return counts;
  }, [folderList, fileList]);

  const childrenOf = useMemo(() => {
    const map = new Map<string | null, TVaultFolder[]>();
    for (const folder of folderList) {
      const key = folder.parent_id;
      map.set(key, [...(map.get(key) ?? []), folder]);
    }
    return map;
  }, [folderList]);

  const openFolder = (id: string | null) => {
    setCurrentFolderId(id);
    setSelectedFile(null);
    setTreeOpen(false);
  };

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
    const count = itemCounts.get(folder.id) ?? 0;
    if (!window.confirm(`Delete “${folder.name}” and its ${count} item${count === 1 ? "" : "s"}?`)) return;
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

  // Shared tree (desktop column and mobile drawer) as a component.
  const tree = (
    <VaultTree folders={folderList} childrenOf={childrenOf} currentFolderId={currentFolderId} onOpen={openFolder} />
  );

  return (
    <div className="relative flex h-full min-h-0">
      {/* Backdrop for the mobile drawer / preview, removed on md+ */}
      {treeOpen && (
        <button
          type="button"
          aria-label="Close folders"
          className="fixed inset-0 z-40 bg-black/40 md:hidden"
          onClick={() => setTreeOpen(false)}
        />
      )}

      {/* Desktop tree */}
      <aside className="hidden w-56 shrink-0 flex-col overflow-y-auto border-r border-subtle p-2 md:flex">{tree}</aside>

      {/* Mobile tree drawer */}
      {treeOpen && (
        <aside className="fixed inset-y-0 left-0 z-50 flex w-72 flex-col overflow-y-auto border-r border-subtle bg-surface-1 p-2 md:hidden">
          {tree}
        </aside>
      )}

      {/* Main */}
      <div className="flex min-w-0 grow flex-col">
        <div className="flex items-center gap-2 border-b border-subtle px-4 py-2">
          {/* Mobile folder-tree toggle */}
          <button
            type="button"
            className="rounded-md p-1.5 text-tertiary hover:bg-layer-1 md:hidden"
            onClick={() => setTreeOpen((v) => !v)}
            aria-label="Folders"
          >
            <MenuOutline className="size-4" />
          </button>

          <div className="flex min-w-0 flex-1 items-center gap-0.5 text-body-sm-regular">
            <button
              type="button"
              className="shrink-0 rounded-sm px-1 py-0.5 text-secondary hover:bg-layer-1"
              onClick={() => openFolder(null)}
            >
              Vault
            </button>
            {crumbs.map((folder) => (
              <span key={folder.id} className="flex min-w-0 items-center gap-0.5">
                <ChevronRightOutline className="size-4 shrink-0 text-tertiary" />
                <button
                  type="button"
                  className="min-w-0 truncate rounded-sm px-1 py-0.5 text-secondary hover:bg-layer-1"
                  onClick={() => openFolder(folder.id)}
                >
                  {folder.name}
                </button>
              </span>
            ))}
          </div>

          <div className="flex shrink-0 items-center gap-2">
            <div className="flex items-center gap-1.5 rounded-md border border-subtle bg-layer-1 px-2 py-1.5 sm:w-52">
              <SearchOutline className="size-3.5 shrink-0 text-tertiary" />
              <input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search"
                className="w-full bg-transparent text-body-sm-regular text-primary outline-none placeholder:text-tertiary"
              />
            </div>
            {canEdit && (
              <>
                <Button
                  variant="secondary"
                  size="md"
                  stretch="auto"
                  label="Upload"
                  onClick={() => fileInputRef.current?.click()}
                  loading={isUploading}
                />
                <Button
                  variant="primary"
                  size="md"
                  stretch="auto"
                  label="New folder"
                  onClick={() => void createFolder()}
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
              </>
            )}
          </div>
        </div>

        <div className="min-h-0 grow overflow-y-auto px-4 py-4">
          <section className="flex flex-col gap-2">
            <h3 className="text-caption-sm-regular text-tertiary">Folders</h3>
            {children.childFolders.length === 0 ? (
              <p className="text-caption-sm-regular text-tertiary">No folders here.</p>
            ) : (
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-4">
                {children.childFolders.map((folder) => (
                  <div
                    key={folder.id}
                    className="group relative rounded-lg border border-subtle bg-surface-2 p-3 hover:border-accent-strong hover:bg-layer-1"
                  >
                    <button
                      type="button"
                      className="flex w-full flex-col gap-2 text-left"
                      onClick={() => openFolder(folder.id)}
                    >
                      <FolderFilled className="size-5 text-accent-primary" />
                      <span className="truncate text-body-sm-medium text-primary">{folder.name}</span>
                      <span className="text-caption-sm-regular text-tertiary">
                        {itemCounts.get(folder.id) ?? 0} items
                      </span>
                    </button>
                    {canEdit && (
                      <span className="absolute top-2 right-2 flex items-center gap-0.5 rounded-md bg-surface-2/90 opacity-0 transition-opacity group-hover:opacity-100">
                        <button
                          type="button"
                          className="rounded-sm px-1 py-0.5 text-caption-sm-regular text-tertiary hover:text-primary"
                          onClick={() => void renameFolder(folder)}
                        >
                          Rename
                        </button>
                        <button
                          type="button"
                          className="rounded-sm px-1 py-0.5 text-caption-sm-regular text-tertiary hover:text-danger-primary"
                          onClick={() => void deleteFolder(folder)}
                        >
                          Delete
                        </button>
                      </span>
                    )}
                  </div>
                ))}
              </div>
            )}
          </section>

          <section className="mt-6 flex flex-col gap-2">
            <h3 className="text-caption-sm-regular text-tertiary">Files</h3>
            {children.childFiles.length === 0 ? (
              <p className="text-caption-sm-regular text-tertiary">No files here. Upload to add one to this folder.</p>
            ) : (
              <div className="flex flex-col rounded-lg border border-subtle">
                {children.childFiles.map((file) => (
                  <div
                    key={file.id}
                    className={cn(
                      "group flex items-center gap-2 border-b border-subtle px-3 py-2 last:border-b-0",
                      selectedFile?.id === file.id ? "bg-accent-subtle" : "hover:bg-layer-1"
                    )}
                  >
                    <button
                      type="button"
                      className="flex min-w-0 flex-1 items-center gap-2.5 text-left"
                      onClick={() => setSelectedFile(selectedFile?.id === file.id ? null : file)}
                    >
                      {file.name.toLowerCase().endsWith(".zip") ? (
                        <FileZipOutline className="size-4 shrink-0 text-tertiary" />
                      ) : (
                        <FileOutline className="size-4 shrink-0 text-tertiary" />
                      )}
                      <span className="min-w-0 truncate text-body-sm-regular text-primary">{file.name}</span>
                    </button>
                    <span className="hidden w-20 shrink-0 text-right text-caption-sm-regular text-tertiary sm:block">
                      {formatSize(file.size)}
                    </span>
                    <span className="hidden w-16 shrink-0 text-right text-caption-sm-regular text-tertiary md:block">
                      {formatDate(file.created_at)}
                    </span>
                    {canEdit && (
                      <span className="flex shrink-0 items-center gap-0.5">
                        <a
                          href={vaultService.downloadUrl(workspaceSlug, projectId, file.asset_uuid)}
                          title="Download"
                          className="rounded-sm p-1 text-tertiary hover:text-primary"
                        >
                          <DownloadOutline className="size-3.5" />
                        </a>
                        <button
                          type="button"
                          className="rounded-sm px-1 py-0.5 text-caption-sm-regular text-tertiary hover:text-primary"
                          onClick={() => void renameFile(file)}
                        >
                          Rename
                        </button>
                        <button
                          type="button"
                          className="rounded-sm px-1 py-0.5 text-caption-sm-regular text-tertiary hover:text-primary"
                          onClick={() => setMoveTarget(file)}
                        >
                          Move
                        </button>
                        <button
                          type="button"
                          className="rounded-sm px-1 py-0.5 text-caption-sm-regular text-tertiary hover:text-danger-primary"
                          onClick={() => void deleteFile(file)}
                        >
                          Delete
                        </button>
                      </span>
                    )}
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>
      </div>

      {/* Preview — right column on md+, full-screen overlay on mobile */}
      {selectedFile && (
        <aside className="fixed inset-0 z-50 flex flex-col bg-surface-1 md:static md:inset-auto md:z-auto md:w-96 md:shrink-0 md:border-l md:border-subtle">
          <div className="flex items-center justify-between gap-2 border-b border-subtle px-3 py-2">
            <span className="min-w-0 truncate text-body-sm-medium text-primary">{selectedFile.name}</span>
            <a
              href={vaultService.downloadUrl(workspaceSlug, projectId, selectedFile.asset_uuid)}
              className="rounded-sm p-1.5 text-tertiary hover:text-primary"
              title="Download"
            >
              <DownloadOutline className="size-4" />
            </a>
            <button
              type="button"
              className="rounded-sm p-1.5 text-tertiary hover:text-primary"
              onClick={() => setSelectedFile(null)}
              aria-label="Close preview"
            >
              <CloseOutline className="size-4" />
            </button>
          </div>
          <div className="min-h-0 grow overflow-y-auto p-3">
            <FilePreview file={selectedFile} workspaceSlug={workspaceSlug} projectId={projectId} />
          </div>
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

function VaultTree(props: {
  folders: TVaultFolder[];
  childrenOf: Map<string | null, TVaultFolder[]>;
  currentFolderId: string | null;
  onOpen: (id: string | null) => void;
}) {
  const { folders, childrenOf, currentFolderId, onOpen } = props;
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());

  const toggle = (id: string) =>
    setCollapsed((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const renderFolder = (folder: TVaultFolder, depth: number) => {
    const kids = childrenOf.get(folder.id) ?? [];
    const isCollapsed = collapsed.has(folder.id);
    return (
      <div key={folder.id}>
        <div className="flex items-center" style={{ paddingLeft: `${depth * 14 + 8}px` }}>
          {kids.length > 0 ? (
            <button
              type="button"
              className="shrink-0 rounded-sm p-0.5 text-tertiary hover:text-primary"
              onClick={() => toggle(folder.id)}
              aria-label={isCollapsed ? "Expand" : "Collapse"}
            >
              {isCollapsed ? <ChevronRightOutline className="size-3.5" /> : <ChevronDownOutline className="size-3.5" />}
            </button>
          ) : (
            <span className="w-4 shrink-0" />
          )}
          <button
            type="button"
            className={cn(
              "flex min-w-0 flex-1 items-center gap-1 rounded-sm px-1 py-1.5 text-left text-caption-sm-regular text-secondary hover:bg-layer-1",
              currentFolderId === folder.id && "bg-layer-1 text-primary"
            )}
            onClick={() => onOpen(folder.id)}
          >
            {currentFolderId === folder.id ? (
              <FolderOpenFilled className="size-4 shrink-0 text-accent-primary" />
            ) : (
              <FolderOutline className="size-4 shrink-0" />
            )}
            <span className="min-w-0 truncate">{folder.name}</span>
          </button>
        </div>
        {!isCollapsed && kids.map((kid) => renderFolder(kid, depth + 1))}
      </div>
    );
  };

  return (
    <>
      <button
        type="button"
        className={cn(
          "flex w-full items-center gap-1 rounded-sm px-2 py-1.5 text-left text-caption-sm-regular text-secondary hover:bg-layer-1",
          currentFolderId === null && "bg-layer-1 text-primary"
        )}
        onClick={() => onOpen(null)}
      >
        <FolderOpenFilled className={cn("size-4 shrink-0", currentFolderId === null ? "text-accent-primary" : "")} />
        <span>Vault root</span>
      </button>
      {folders.filter((folder) => folder.parent_id === null).map((folder) => renderFolder(folder, 0))}
    </>
  );
}
