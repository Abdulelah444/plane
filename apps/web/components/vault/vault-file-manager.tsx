/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { observer } from "mobx-react";
import useSWR from "swr";
import { useSearchParams } from "react-router";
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
import { Icon } from "@makeplane/propel/components/icon";
import { IconButton } from "@makeplane/propel/components/icon-button";
import { Menu, MenuContent, MenuItem, MenuTrigger } from "@makeplane/propel/components/menu";
import {
  BracesOutline,
  ChevronDownOutline,
  ChevronRightOutline,
  CloseOutline,
  DeleteOutline,
  DownloadOutline,
  EditOutline,
  FileOutline,
  FileSpreadsheetOutline,
  FileZipOutline,
  FolderFilled,
  FolderOpenFilled,
  FolderOutline,
  FullScreenOutline,
  ImageOutline,
  MenuOutline,
  MinimizeOutline,
  MoreHorizontalOutline,
  MusicOutline,
  SearchOutline,
  VideoOutline,
} from "@makeplane/propel/icons";
import type { TContextMenuItem } from "@plane/blocks/context-menu";
import { ContextMenu, getRenderableItems, resolveItemVariant } from "@plane/blocks/context-menu";
import { setToast } from "@plane/blocks/toast";
import { VaultService } from "@plane/services";
import type { TVaultFile, TVaultFolder } from "@plane/types";
import { cn } from "@plane/utils";
// hooks
import { useCopilotContext } from "@/hooks/store/use-copilot-context";
// local imports
import { classifyFile, FilePreview } from "./file-preview";
// oxlint-disable-next-line import/no-unassigned-import
import "./vault.css";

const vaultService = new VaultService();

const PREVIEW_WIDTH_KEY = "plane-vault-preview-width";
const MIN_PREVIEW_WIDTH = 360;
const DEFAULT_PREVIEW_WIDTH = "45%";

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

const fileIcon = (file: TVaultFile) => {
  if (file.name.toLowerCase().endsWith(".zip")) return <FileZipOutline className="size-4 shrink-0 text-tertiary" />;
  const kind = classifyFile(file);
  switch (kind) {
    case "image":
      return <ImageOutline className="size-4 shrink-0 text-tertiary" />;
    case "video":
      return <VideoOutline className="size-4 shrink-0 text-tertiary" />;
    case "audio":
      return <MusicOutline className="size-4 shrink-0 text-tertiary" />;
    case "csv":
      return <FileSpreadsheetOutline className="size-4 shrink-0 text-tertiary" />;
    case "code":
      return <BracesOutline className="size-4 shrink-0 text-tertiary" />;
    default:
      return <FileOutline className="size-4 shrink-0 text-tertiary" />;
  }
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

  const [searchParams, setSearchParams] = useSearchParams();
  // The current folder and selected file live in the URL (?folder=..&file=..) so a
  // remount (or a refresh / back navigation) never loses the user's place.
  const currentFolderId = searchParams.get("folder") ?? null;
  const selectedFileId = searchParams.get("file") ?? null;
  const selectedFile = useMemo(
    () => (selectedFileId ? (fileList.find((file) => file.id === selectedFileId) ?? null) : null),
    [fileList, selectedFileId]
  );
  const currentFolder = useMemo(
    () => (currentFolderId ? (folderList.find((folder) => folder.id === currentFolderId) ?? null) : null),
    [folderList, currentFolderId]
  );

  // Register the vault folder and the open file as copilot screen context. A
  // folder path is reconstructed from the parent chain so the model can read it.
  const folderPath = useMemo(() => {
    if (!currentFolder) return "/";
    const parts: string[] = [];
    let cursor: TVaultFolder | null = currentFolder;
    while (cursor) {
      parts.unshift(cursor.name);
      cursor = cursor.parent_id ? (folderList.find((folder) => folder.id === cursor?.parent_id) ?? null) : null;
    }
    return `/${parts.join("/")}`;
  }, [currentFolder, folderList]);
  useCopilotContext(
    currentFolder
      ? {
          type: "vault_folder",
          id: currentFolder.id,
          title: currentFolder.name,
          path: folderPath,
          name: currentFolder.name,
        }
      : null
  );
  useCopilotContext(
    selectedFile
      ? {
          type: "vault_file",
          id: selectedFile.id,
          title: selectedFile.name,
          name: selectedFile.name,
          size: selectedFile.size,
          file_type: selectedFile.file_type,
          folder_id: selectedFile.folder_id,
        }
      : null
  );

  const [fullscreenPreview, setFullscreenPreview] = useState(false);
  const [query, setQuery] = useState("");
  const [isUploading, setIsUploading] = useState(false);
  const [moveTarget, setMoveTarget] = useState<TVaultFile | null>(null);
  const [treeOpen, setTreeOpen] = useState(false);
  // Narrow viewport (<= ~900px): the preview becomes a full-screen sheet over
  // the list instead of a cramped side panel. Width-based, not touch-based.
  const [isNarrow, setIsNarrow] = useState(false);
  useEffect(() => {
    if (typeof window === "undefined" || !window.matchMedia) return;
    const mediaQuery = window.matchMedia("(max-width: 899.98px)");
    const update = () => setIsNarrow(mediaQuery.matches);
    update();
    mediaQuery.addEventListener("change", update);
    return () => mediaQuery.removeEventListener("change", update);
  }, []);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const writeParams = useCallback(
    (patch: (params: URLSearchParams) => void) => {
      const next = new URLSearchParams(searchParams);
      patch(next);
      setSearchParams(next, { preventScrollReset: true });
    },
    [searchParams, setSearchParams]
  );

  // Resizable preview width; 0 means the responsive default (45% of the vault).
  const [previewWidth, setPreviewWidth] = useState<number>(() => {
    if (typeof window === "undefined") return 0;
    const stored = Number(window.localStorage.getItem(PREVIEW_WIDTH_KEY));
    return Number.isFinite(stored) && stored >= MIN_PREVIEW_WIDTH ? stored : 0;
  });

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

  // Register the current folder's contents as a copilot list layer.
  const vaultItems = [
    ...children.childFolders.slice(0, 30).map((folder) => ({ id: folder.id, name: folder.name, kind: "folder" })),
    ...children.childFiles.slice(0, 30).map((file) => ({ id: file.id, name: file.name, kind: "file" })),
  ].slice(0, 30);
  useCopilotContext({
    type: "list",
    id: currentFolder?.id ?? "vault-root",
    title: currentFolder?.name ?? "Vault",
    kind: "vault",
    label: currentFolder ? `contents of folder ${currentFolder.name}` : "contents of the vault",
    layout: "list",
    count: children.childFolders.length + children.childFiles.length,
    shown: vaultItems.length,
    items: vaultItems,
  });

  const openFolder = useCallback(
    (id: string | null) => {
      setFullscreenPreview(false);
      setTreeOpen(false);
      writeParams((params) => {
        if (id) params.set("folder", id);
        else params.delete("folder");
        params.delete("file");
      });
    },
    [writeParams]
  );

  const openFile = useCallback(
    (id: string | null) => {
      writeParams((params) => {
        if (id) params.set("file", id);
        else params.delete("file");
      });
    },
    [writeParams]
  );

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
    if (currentFolderId === folder.id) openFolder(folder.parent_id);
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
    if (selectedFile?.id === file.id) openFile(null);
    void mutateFiles();
  };

  const commitMove = async (targetFolderId: string | null) => {
    if (!moveTarget) return;
    await vaultService.updateFile(workspaceSlug, projectId, moveTarget.id, { folder_id: targetFolderId });
    setMoveTarget(null);
    if (selectedFile?.id === moveTarget.id) openFile(null);
    void mutateFiles();
  };

  const handleWidthChange = useCallback((w: number) => {
    setPreviewWidth(w);
    try {
      window.localStorage.setItem(PREVIEW_WIDTH_KEY, String(w));
    } catch {
      // Storage may be unavailable; the width still applies for this session.
    }
  }, []);

  // Prev/next file navigation (fullscreen arrow keys + toolbar).
  const visibleFiles = children.childFiles;
  const navigateFile = useCallback(
    (direction: -1 | 1) => {
      if (!selectedFile) return;
      const index = visibleFiles.findIndex((file) => file.id === selectedFile.id);
      if (index === -1) return;
      const next = visibleFiles[index + direction];
      if (next) openFile(next.id);
    },
    [selectedFile, visibleFiles, openFile]
  );

  // Fullscreen: Esc closes, arrows move to the previous/next file.
  useEffect(() => {
    if (!fullscreenPreview) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setFullscreenPreview(false);
      else if (event.key === "ArrowLeft") navigateFile(-1);
      else if (event.key === "ArrowRight") navigateFile(1);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [fullscreenPreview, navigateFile]);

  // Offset the global Copilot floating button while the side preview is open.
  useEffect(() => {
    const open = !!selectedFile && !fullscreenPreview;
    if (open) {
      document.body.dataset.vaultPreviewOpen = "true";
      document.body.style.setProperty(
        "--vault-preview-width",
        previewWidth > 0 ? `${previewWidth}px` : DEFAULT_PREVIEW_WIDTH
      );
    } else {
      delete document.body.dataset.vaultPreviewOpen;
      document.body.style.removeProperty("--vault-preview-width");
    }
  }, [selectedFile, fullscreenPreview, previewWidth]);

  const downloadUrl = (file: TVaultFile) => vaultService.downloadUrl(workspaceSlug, projectId, file.asset_uuid);

  const buildFileItems = (file: TVaultFile): TContextMenuItem[] => [
    {
      key: "download",
      title: "Download",
      icon: DownloadOutline,
      action: () => window.open(downloadUrl(file), "_blank"),
    },
    { key: "rename", title: "Rename", icon: EditOutline, action: () => void renameFile(file) },
    { key: "move", title: "Move", icon: FolderOutline, action: () => setMoveTarget(file) },
    { key: "delete", title: "Delete", icon: DeleteOutline, variant: "danger", action: () => void deleteFile(file) },
  ];

  // Shared tree (desktop column and mobile drawer).
  const tree = (
    <VaultTree folders={folderList} childrenOf={childrenOf} currentFolderId={currentFolderId} onOpen={openFolder} />
  );

  return (
    <div className="relative flex h-full min-h-0 overflow-hidden">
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
                  <FileRow
                    key={file.id}
                    file={file}
                    selected={selectedFile?.id === file.id}
                    canEdit={canEdit}
                    onOpen={() => openFile(selectedFile?.id === file.id ? null : file.id)}
                    onFullscreen={() => {
                      openFile(file.id);
                      setFullscreenPreview(true);
                    }}
                    items={buildFileItems(file)}
                  />
                ))}
              </div>
            )}
          </section>
        </div>
      </div>

      {/* Preview — resizable side panel (desktop) or full overlay (mobile / fullscreen). */}
      {selectedFile && !fullscreenPreview && !isNarrow && (
        <PreviewPanel
          file={selectedFile}
          workspaceSlug={workspaceSlug}
          projectId={projectId}
          fullscreen={false}
          width={previewWidth}
          onWidthChange={handleWidthChange}
          onClose={() => openFile(null)}
          onToggleFullscreen={() => setFullscreenPreview(true)}
        />
      )}

      {/* Fullscreen / mobile overlay */}
      {selectedFile && (fullscreenPreview || isNarrow) && (
        <PreviewPanel
          file={selectedFile}
          workspaceSlug={workspaceSlug}
          projectId={projectId}
          fullscreen
          width={previewWidth}
          onWidthChange={handleWidthChange}
          onClose={() => {
            openFile(null);
            setFullscreenPreview(false);
          }}
          onToggleFullscreen={() => setFullscreenPreview(false)}
        />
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

function FileRow(props: {
  file: TVaultFile;
  selected: boolean;
  canEdit: boolean;
  onOpen: () => void;
  onFullscreen: () => void;
  items: TContextMenuItem[];
}) {
  const { file, selected, canEdit, onOpen, onFullscreen, items } = props;
  const rowRef = useRef<HTMLDivElement | null>(null);

  return (
    <div
      ref={rowRef}
      onDoubleClick={onFullscreen}
      className={cn(
        "group flex cursor-default items-center gap-2 border-b border-subtle px-3 py-2 last:border-b-0",
        selected ? "bg-accent-subtle" : "hover:bg-layer-1"
      )}
    >
      <button
        type="button"
        className="flex min-w-0 flex-1 items-center gap-2.5 text-left"
        onClick={onOpen}
        onDoubleClick={(e) => e.stopPropagation()}
      >
        {fileIcon(file)}
        <span className="min-w-0 flex-1 truncate text-body-sm-regular text-primary">{file.name}</span>
      </button>
      <span className="hidden w-20 shrink-0 text-right text-caption-sm-regular text-tertiary sm:block">
        {formatSize(file.size)}
      </span>
      <span className="hidden w-16 shrink-0 text-right text-caption-sm-regular text-tertiary md:block">
        {formatDate(file.created_at)}
      </span>

      {canEdit && (
        <Menu>
          <MenuTrigger
            render={
              <IconButton
                variant="ghost"
                size="sm"
                aria-label="More actions"
                icon={<Icon icon={MoreHorizontalOutline} />}
                onClick={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                }}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") e.stopPropagation();
                }}
              />
            }
          />
          <MenuContent side="bottom" align="end">
            {getRenderableItems(items).map((item) => (
              <MenuItem
                key={item.key}
                variant={resolveItemVariant(item)}
                label={item.title ?? ""}
                description={item.description}
                icon={item.icon && <Icon icon={item.icon} />}
                disabled={item.disabled}
                closeOnClick={item.closeOnClick}
                onClick={(e) => {
                  e.stopPropagation();
                  item.action?.();
                }}
              />
            ))}
          </MenuContent>
        </Menu>
      )}

      <ContextMenu parentRef={rowRef} items={items} />
    </div>
  );
}

function PreviewPanel(props: {
  file: TVaultFile;
  workspaceSlug: string;
  projectId: string;
  fullscreen: boolean;
  width: number;
  onWidthChange: (w: number) => void;
  onClose: () => void;
  onToggleFullscreen: () => void;
}) {
  const { file, workspaceSlug, projectId, fullscreen, width, onWidthChange, onClose, onToggleFullscreen } = props;
  const panelRef = useRef<HTMLElement | null>(null);

  const startDrag = (event: React.PointerEvent) => {
    event.preventDefault();
    const startX = event.clientX;
    const startWidth = panelRef.current?.getBoundingClientRect().width ?? MIN_PREVIEW_WIDTH;

    const move = (ev: PointerEvent) => {
      const delta = startX - ev.clientX;
      const next = Math.max(MIN_PREVIEW_WIDTH, Math.min(startWidth + delta, window.innerWidth - 420));
      onWidthChange(Math.round(next));
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };

  if (fullscreen) {
    return (
      <div className="fixed inset-0 z-50 flex flex-col bg-surface-1">
        <PreviewToolbar
          file={file}
          workspaceSlug={workspaceSlug}
          projectId={projectId}
          fullscreen
          onClose={onClose}
          onToggleFullscreen={onToggleFullscreen}
        />
        <div className="min-h-0 grow">
          <Suspense fallback={<PreviewSkeleton />}>
            <FilePreview file={file} workspaceSlug={workspaceSlug} projectId={projectId} fullscreen />
          </Suspense>
        </div>
      </div>
    );
  }

  return (
    <aside
      ref={panelRef}
      className="flex shrink-0 border-l border-subtle bg-surface-1"
      style={width > 0 ? { width } : { width: DEFAULT_PREVIEW_WIDTH, minWidth: MIN_PREVIEW_WIDTH, maxWidth: "70%" }}
    >
      <div
        role="separator"
        aria-orientation="vertical"
        className="hover:bg-accent-strong active:bg-accent-strong w-1.5 shrink-0 cursor-col-resize"
        style={{ touchAction: "none" }}
        onPointerDown={startDrag}
      />
      <div className="flex min-w-0 flex-1 flex-col">
        <PreviewToolbar
          file={file}
          workspaceSlug={workspaceSlug}
          projectId={projectId}
          fullscreen={false}
          onClose={onClose}
          onToggleFullscreen={onToggleFullscreen}
        />
        <div className="min-h-0 grow">
          <Suspense fallback={<PreviewSkeleton />}>
            <FilePreview file={file} workspaceSlug={workspaceSlug} projectId={projectId} fullscreen={false} />
          </Suspense>
        </div>
      </div>
    </aside>
  );
}

function PreviewSkeleton() {
  return (
    <div className="flex h-full flex-col items-center justify-center gap-3 p-6">
      <div className="h-4 w-32 animate-pulse rounded-sm bg-layer-1" />
      <div className="h-2/3 w-4/5 animate-pulse rounded-sm bg-layer-1" />
    </div>
  );
}

function PreviewToolbar(props: {
  file: TVaultFile;
  workspaceSlug: string;
  projectId: string;
  fullscreen: boolean;
  onClose: () => void;
  onToggleFullscreen: () => void;
}) {
  const { file, workspaceSlug, projectId, fullscreen, onClose, onToggleFullscreen } = props;

  return (
    <div className="flex shrink-0 items-center gap-1 border-b border-subtle px-2 py-1.5">
      <span className="min-w-0 flex-1 truncate px-1 text-body-sm-medium text-primary">{file.name}</span>
      <button
        type="button"
        className="rounded-sm p-1.5 text-tertiary hover:bg-layer-1 hover:text-primary"
        onClick={onToggleFullscreen}
        aria-label={fullscreen ? "Exit full screen" : "Open full screen"}
        title={fullscreen ? "Exit full screen" : "Open full screen"}
      >
        {fullscreen ? <MinimizeOutline className="size-4" /> : <FullScreenOutline className="size-4" />}
      </button>
      <a
        href={vaultService.downloadUrl(workspaceSlug, projectId, file.asset_uuid)}
        className="rounded-sm p-1.5 text-tertiary hover:bg-layer-1 hover:text-primary"
        title="Download"
      >
        <DownloadOutline className="size-4" />
      </a>
      <button
        type="button"
        className="rounded-sm p-1.5 text-tertiary hover:bg-layer-1 hover:text-primary"
        onClick={onClose}
        aria-label="Close preview"
      >
        <CloseOutline className="size-4" />
      </button>
    </div>
  );
}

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
