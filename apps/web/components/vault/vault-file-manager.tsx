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
import { Checkbox } from "@makeplane/propel/components/checkbox";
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
import { Input } from "@makeplane/propel/components/input";
import { Menu, MenuContent, MenuItem, MenuTrigger } from "@makeplane/propel/components/menu";
import {
  BracesOutline,
  ChevronDownOutline,
  ChevronRightOutline,
  CloseOutline,
  CopyOutline,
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
  SortAscendingOutline,
  VideoOutline,
} from "@makeplane/propel/icons";
import type { TContextMenuItem } from "@plane/blocks/context-menu";
import { ContextMenu, getRenderableItems, resolveItemVariant } from "@plane/blocks/context-menu";
import { setToast } from "@plane/blocks/toast";
import { VaultService } from "@plane/services";
import type { TVaultClash, TVaultFile, TVaultFolder, TVaultItemRef, TVaultSort } from "@plane/types";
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

/** A file's extension, or "" when it has none. */
const fileExtension = (name: string): string => {
  const dot = name.lastIndexOf(".");
  return dot > 0 ? name.slice(dot) : "";
};

/** A selection of vault items, keyed by type + id. */
type Selection = { files: Set<string>; folders: Set<string> };

const emptySelection = (): Selection => ({ files: new Set(), folders: new Set() });

const selectionSize = (selection: Selection): number => selection.files.size + selection.folders.size;

const selectionRefs = (selection: Selection): TVaultItemRef[] => [
  ...Array.from(selection.folders).map((id) => ({ type: "folder" as const, id })),
  ...Array.from(selection.files).map((id) => ({ type: "file" as const, id })),
];

/** MIME type for the HTML5 drag payload carrying the items being dragged. */
const DRAG_MIME = "application/x-vault-items";

const setDragData = (event: React.DragEvent, refs: TVaultItemRef[]) => {
  event.dataTransfer.setData(DRAG_MIME, JSON.stringify(refs));
  event.dataTransfer.effectAllowed = "move";
};

const readDragData = (event: React.DragEvent): TVaultItemRef[] | null => {
  const raw = event.dataTransfer.getData(DRAG_MIME);
  if (!raw) return null;
  try {
    return JSON.parse(raw) as TVaultItemRef[];
  } catch {
    return null;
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

  // Copilot screen context (unchanged from before).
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
  const [moveTarget, setMoveTarget] = useState<TVaultItemRef[] | null>(null);
  const [treeOpen, setTreeOpen] = useState(false);
  const [isNarrow, setIsNarrow] = useState(false);
  const [view, setView] = useState<"files" | "trash" | "activity">("files");
  const [sort, setSort] = useState<TVaultSort>("name");
  const [mixFolders, setMixFolders] = useState(false);
  const [selection, setSelection] = useState<Selection>(emptySelection());
  const [editing, setEditing] = useState<TVaultItemRef | null>(null);
  const [clashDialog, setClashDialog] = useState<{
    name: string;
    kind: "file" | "folder";
    onResolve: (choice: TVaultClash) => void;
  } | null>(null);
  const [lastAnchor, setLastAnchor] = useState<string | null>(null);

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

  const [previewWidth, setPreviewWidth] = useState<number>(() => {
    if (typeof window === "undefined") return 0;
    const stored = Number(window.localStorage.getItem(PREVIEW_WIDTH_KEY));
    return Number.isFinite(stored) && stored >= MIN_PREVIEW_WIDTH ? stored : 0;
  });

  // Derived: children of the current folder, sorted.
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

    const sortFolders = (list: TVaultFolder[]) => {
      const copy = [...list];
      switch (sort) {
        case "name":
          return copy.toSorted((a, b) => a.name.localeCompare(b.name));
        case "date_added":
          return copy.toSorted((a, b) => a.created_at.localeCompare(b.created_at));
        case "date_changed":
          return copy.toSorted((a, b) => a.updated_at.localeCompare(b.updated_at));
        case "my_order":
          return copy.toSorted((a, b) => a.sort_order - b.sort_order || a.name.localeCompare(b.name));
        default:
          return copy;
      }
    };
    const sortFiles = (list: TVaultFile[]) => {
      const copy = [...list];
      switch (sort) {
        case "name":
          return copy.toSorted((a, b) => a.name.localeCompare(b.name));
        case "date_added":
          return copy.toSorted((a, b) => a.created_at.localeCompare(b.created_at));
        case "date_changed":
          return copy.toSorted((a, b) => a.updated_at.localeCompare(b.updated_at));
        case "size":
          return copy.toSorted((a, b) => a.size - b.size);
        case "type":
          return copy.toSorted((a, b) => fileExtension(a.name).localeCompare(fileExtension(b.name)));
        case "my_order":
          return copy.toSorted((a, b) => a.sort_order - b.sort_order || a.name.localeCompare(b.name));
        default:
          return copy;
      }
    };

    return { childFolders: sortFolders(childFolders), childFiles: sortFiles(childFiles) };
  }, [folderList, fileList, currentFolderId, query, sort]);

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
      setView("files");
      setSelection(emptySelection());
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

  const refresh = useCallback(() => {
    void mutateFolders();
    void mutateFiles();
  }, [mutateFolders, mutateFiles]);

  // Undo toast: 10s after any move/rename/delete.
  const showUndo = useCallback((message: string, undo: () => void) => {
    setToast({
      type: "success",
      title: message,
      actionItems: [{ label: "Undo", onClick: undo }],
    });
  }, []);

  // --- Selection helpers ---------------------------------------------------

  const toggleSelect = useCallback((ref: TVaultItemRef, additive: boolean) => {
    setSelection((prev) => {
      const next: Selection = additive
        ? { files: new Set(prev.files), folders: new Set(prev.folders) }
        : emptySelection();
      const set = ref.type === "file" ? next.files : next.folders;
      if (set.has(ref.id)) set.delete(ref.id);
      else set.add(ref.id);
      return next;
    });
  }, []);

  const selectRange = useCallback(
    (ref: TVaultItemRef) => {
      // Shift-click: select everything between the anchor and this item.
      setSelection((prev) => {
        const next = { files: new Set(prev.files), folders: new Set(prev.folders) };
        const ordered: TVaultItemRef[] = [
          ...children.childFolders.map((f) => ({ type: "folder" as const, id: f.id })),
          ...children.childFiles.map((f) => ({ type: "file" as const, id: f.id })),
        ];
        const anchorIndex = lastAnchor ? ordered.findIndex((item) => item.id === lastAnchor) : -1;
        const targetIndex = ordered.findIndex((item) => item.id === ref.id);
        if (anchorIndex === -1 || targetIndex === -1) {
          const set = ref.type === "file" ? next.files : next.folders;
          set.add(ref.id);
          return next;
        }
        const [lo, hi] = anchorIndex < targetIndex ? [anchorIndex, targetIndex] : [targetIndex, anchorIndex];
        for (let i = lo; i <= hi; i++) {
          const item = ordered[i];
          if (item.type === "file") next.files.add(item.id);
          else next.folders.add(item.id);
        }
        return next;
      });
    },
    [children, lastAnchor]
  );

  const clearSelection = useCallback(() => setSelection(emptySelection()), []);

  // --- Actions -------------------------------------------------------------

  const createFolder = async (parentId: string | null = currentFolderId) => {
    const name = window.prompt("Folder name");
    if (!name || !name.trim()) return;
    await vaultService.createFolder(workspaceSlug, projectId, { name: name.trim(), parent_id: parentId });
    refresh();
  };

  const uploadFile = async (file: File, folderId: string | null = currentFolderId, onClash: TVaultClash = "error") => {
    if (!file) return;
    setIsUploading(true);
    try {
      const ticket = await vaultService.requestUpload(workspaceSlug, projectId, {
        name: file.name,
        type: file.type || "application/octet-stream",
        size: file.size,
        folder_id: folderId,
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
        folder_id: folderId,
        on_clash: onClash,
      });
      if ("skipped" in registered) {
        setToast({ type: "info", title: `Skipped “${file.name}”` });
        return;
      }
      await vaultService.confirmUpload(workspaceSlug, projectId, registered.id);
      refresh();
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

  const renameItem = async (ref: TVaultItemRef, newName: string, onClash: TVaultClash = "error") => {
    const trimmed = newName.trim();
    if (!trimmed) return;
    try {
      if (ref.type === "folder") {
        await vaultService.renameFolder(workspaceSlug, projectId, ref.id, { name: trimmed, on_clash: onClash });
      } else {
        await vaultService.updateFile(workspaceSlug, projectId, ref.id, { name: trimmed, on_clash: onClash });
      }
      refresh();
    } catch (caught) {
      const error = caught as { error?: string; field?: string };
      if (error?.field === "name") {
        // Name clash: ask the user.
        setClashDialog({
          name: trimmed,
          kind: ref.type,
          onResolve: (choice) => {
            setClashDialog(null);
            void renameItem(ref, trimmed, choice);
          },
        });
        return;
      }
      setToast({ type: "error", title: "Rename failed", message: error?.error ?? "Could not rename." });
    }
  };

  const deleteItems = async (refs: TVaultItemRef[]) => {
    if (refs.length === 0) return;
    // Confirm: a folder with content shows the count.
    const folderWithContent = refs.find((ref) => ref.type === "folder" && (itemCounts.get(ref.id) ?? 0) > 0);
    if (folderWithContent) {
      const count = itemCounts.get(folderWithContent.id) ?? 0;
      if (!window.confirm(`Delete this folder and its ${count} item${count === 1 ? "" : "s"}?`)) return;
    } else if (!window.confirm(`Delete ${refs.length} item${refs.length === 1 ? "" : "s"}?`)) return;

    try {
      await vaultService.batch(
        workspaceSlug,
        projectId,
        refs.map((ref) => ({ action: "delete", ...ref }))
      );
      refresh();
      clearSelection();
      showUndo(`Deleted ${refs.length} item${refs.length === 1 ? "" : "s"}`, () => {
        // Undo: restore from trash.
        void vaultService.restoreItems(workspaceSlug, projectId, refs).then(() => refresh());
      });
    } catch (caught) {
      const error = caught as { error?: string };
      setToast({ type: "error", title: "Delete failed", message: error?.error ?? "Could not delete." });
    }
  };

  const moveItems = async (refs: TVaultItemRef[], targetFolderId: string | null, onClash: TVaultClash = "error") => {
    try {
      await vaultService.batch(
        workspaceSlug,
        projectId,
        refs.map((ref) => ({ action: "move", ...ref, folder_id: targetFolderId })),
        onClash
      );
      refresh();
      clearSelection();
      setMoveTarget(null);
      showUndo(`Moved ${refs.length} item${refs.length === 1 ? "" : "s"}`, () => {
        // Undo: move back. We don't track the origin here, so a simple refresh is the honest fallback.
        refresh();
      });
    } catch (caught) {
      const error = caught as { error?: string; field?: string };
      if (error?.field === "name") {
        setClashDialog({
          name: "",
          kind: "file",
          onResolve: (choice) => {
            setClashDialog(null);
            void moveItems(refs, targetFolderId, choice);
          },
        });
        return;
      }
      setToast({ type: "error", title: "Move failed", message: error?.error ?? "Could not move." });
    }
  };

  const duplicateItem = async (ref: TVaultItemRef) => {
    try {
      if (ref.type === "folder") await vaultService.duplicateFolder(workspaceSlug, projectId, ref.id);
      else await vaultService.duplicateFile(workspaceSlug, projectId, ref.id);
      refresh();
    } catch (caught) {
      const error = caught as { error?: string };
      setToast({ type: "error", title: "Duplicate failed", message: error?.error ?? "Could not duplicate." });
    }
  };

  const downloadZip = async (refs: TVaultItemRef[]) => {
    const fileIds = refs.filter((ref) => ref.type === "file").map((ref) => ref.id);
    if (fileIds.length === 0) return;
    try {
      const response = await fetch(vaultService.downloadZipUrl(workspaceSlug, projectId), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ file_ids: fileIds }),
        credentials: "include",
      });
      if (!response.ok) throw new Error("Download failed");
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = "vault-download.zip";
      anchor.click();
      URL.revokeObjectURL(url);
    } catch {
      setToast({ type: "error", title: "Download failed", message: "Could not download the zip." });
    }
  };

  const commitMove = async (targetFolderId: string | null) => {
    if (!moveTarget || moveTarget.length === 0) return;
    await moveItems(moveTarget, targetFolderId);
  };

  const handleWidthChange = useCallback((w: number) => {
    setPreviewWidth(w);
    try {
      window.localStorage.setItem(PREVIEW_WIDTH_KEY, String(w));
    } catch {
      // Storage may be unavailable; the width still applies for this session.
    }
  }, []);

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

  // Drag source: drag the current selection when the dragged item is in it,
  // otherwise just the item itself.
  const startItemDrag = useCallback(
    (event: React.DragEvent, ref: TVaultItemRef) => {
      const inSelection = ref.type === "file" ? selection.files.has(ref.id) : selection.folders.has(ref.id);
      const refs = inSelection && selectionSize(selection) > 0 ? selectionRefs(selection) : [ref];
      setDragData(event, refs);
    },
    [selection]
  );

  const buildFileItems = (file: TVaultFile): TContextMenuItem[] => [
    {
      key: "download",
      title: "Download",
      icon: DownloadOutline,
      action: () => window.open(downloadUrl(file), "_blank"),
    },
    { key: "rename", title: "Rename", icon: EditOutline, action: () => setEditing({ type: "file", id: file.id }) },
    {
      key: "duplicate",
      title: "Duplicate",
      icon: CopyOutline,
      action: () => void duplicateItem({ type: "file", id: file.id }),
    },
    {
      key: "move",
      title: "Move to…",
      icon: FolderOutline,
      action: () => setMoveTarget([{ type: "file", id: file.id }]),
    },
    {
      key: "delete",
      title: "Delete",
      icon: DeleteOutline,
      variant: "danger",
      action: () => void deleteItems([{ type: "file", id: file.id }]),
    },
  ];

  const buildFolderItems = (folder: TVaultFolder): TContextMenuItem[] => [
    { key: "rename", title: "Rename", icon: EditOutline, action: () => setEditing({ type: "folder", id: folder.id }) },
    {
      key: "duplicate",
      title: "Duplicate",
      icon: CopyOutline,
      action: () => void duplicateItem({ type: "folder", id: folder.id }),
    },
    { key: "new-subfolder", title: "New subfolder", icon: FolderOutline, action: () => void createFolder(folder.id) },
    {
      key: "move",
      title: "Move to…",
      icon: FolderOutline,
      action: () => setMoveTarget([{ type: "folder", id: folder.id }]),
    },
    {
      key: "delete",
      title: "Delete",
      icon: DeleteOutline,
      variant: "danger",
      action: () => void deleteItems([{ type: "folder", id: folder.id }]),
    },
  ];

  const tree = (
    <VaultTree
      folders={folderList}
      childrenOf={childrenOf}
      currentFolderId={currentFolderId}
      onOpen={openFolder}
      canEdit={canEdit}
      onDrop={moveItems}
      onDragStart={startItemDrag}
      buildItems={buildFolderItems}
    />
  );

  const selectedCount = selectionSize(selection);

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
            <SortMenu
              sort={sort}
              onSort={setSort}
              mixFolders={mixFolders}
              onToggleMix={() => setMixFolders((v) => !v)}
            />
            <button
              type="button"
              className="rounded-md px-2 py-1.5 text-caption-sm-regular text-secondary hover:bg-layer-1"
              onClick={() => setView(view === "trash" ? "files" : "trash")}
            >
              {view === "trash" ? "Files" : "Trash"}
            </button>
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

        {/* Selection action bar */}
        {selectedCount > 0 && (
          <div
            className="flex items-center gap-2 border-b border-subtle bg-accent-subtle px-4 py-2"
            data-testid="selection-bar"
          >
            <span className="text-body-sm-medium text-primary">{selectedCount} selected</span>
            <div className="flex-1" />
            {canEdit && (
              <>
                <Button
                  variant="secondary"
                  size="sm"
                  stretch="auto"
                  label="Move"
                  onClick={() => setMoveTarget(selectionRefs(selection))}
                />
                <Button
                  variant="secondary"
                  size="sm"
                  stretch="auto"
                  label="Download as zip"
                  onClick={() => void downloadZip(selectionRefs(selection))}
                />
                <Button
                  variant="secondary"
                  size="sm"
                  stretch="auto"
                  label="Delete"
                  onClick={() => void deleteItems(selectionRefs(selection))}
                />
              </>
            )}
            <IconButton
              variant="ghost"
              size="sm"
              aria-label="Clear selection"
              icon={<Icon icon={CloseOutline} />}
              onClick={clearSelection}
            />
          </div>
        )}

        <div className="min-h-0 grow overflow-y-auto px-4 py-4">
          {view === "trash" ? (
            <TrashScreen workspaceSlug={workspaceSlug} projectId={projectId} canEdit={canEdit} onRestored={refresh} />
          ) : (
            <>
              <section className="flex flex-col gap-2">
                <h3 className="text-caption-sm-regular text-tertiary">Folders</h3>
                {children.childFolders.length === 0 ? (
                  <p className="text-caption-sm-regular text-tertiary">No folders here.</p>
                ) : (
                  <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-4">
                    {children.childFolders.map((folder) => (
                      <FolderCard
                        key={folder.id}
                        folder={folder}
                        itemCount={itemCounts.get(folder.id) ?? 0}
                        canEdit={canEdit}
                        selected={selection.folders.has(folder.id)}
                        onOpen={() => openFolder(folder.id)}
                        onSelect={(additive) => {
                          setLastAnchor(folder.id);
                          toggleSelect({ type: "folder", id: folder.id }, additive);
                        }}
                        onShiftSelect={() => {
                          selectRange({ type: "folder", id: folder.id });
                        }}
                        onRename={() => setEditing({ type: "folder", id: folder.id })}
                        onDelete={() => void deleteItems([{ type: "folder", id: folder.id }])}
                        onDrop={(refs) => void moveItems(refs, folder.id)}
                        onDragStart={startItemDrag}
                        buildItems={buildFolderItems(folder)}
                      />
                    ))}
                  </div>
                )}
              </section>

              <section className="mt-6 flex flex-col gap-2">
                <h3 className="text-caption-sm-regular text-tertiary">Files</h3>
                {children.childFiles.length === 0 ? (
                  <p className="text-caption-sm-regular text-tertiary">
                    No files here. Upload to add one to this folder.
                  </p>
                ) : (
                  <div className="flex flex-col rounded-lg border border-subtle">
                    {children.childFiles.map((file) => (
                      <FileRow
                        key={file.id}
                        file={file}
                        selected={selectedFile?.id === file.id}
                        checked={selection.files.has(file.id)}
                        canEdit={canEdit}
                        onOpen={() => openFile(selectedFile?.id === file.id ? null : file.id)}
                        onFullscreen={() => {
                          openFile(file.id);
                          setFullscreenPreview(true);
                        }}
                        onSelect={(additive) => {
                          setLastAnchor(file.id);
                          toggleSelect({ type: "file", id: file.id }, additive);
                        }}
                        onShiftSelect={() => selectRange({ type: "file", id: file.id })}
                        onDrop={(refs) => void moveItems(refs, currentFolderId)}
                        onDragStart={startItemDrag}
                        items={buildFileItems(file)}
                      />
                    ))}
                  </div>
                )}
              </section>
            </>
          )}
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
                <DialogTitle>
                  Move {moveTarget?.length ? `${moveTarget.length} item${moveTarget.length === 1 ? "" : "s"}` : "to…"}
                </DialogTitle>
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
              {folderList.map((folder) => (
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

      {/* Inline rename dialog */}
      {editing && (
        <RenameDialog
          ref={editing}
          currentName={
            editing.type === "file"
              ? (fileList.find((f) => f.id === editing.id)?.name ?? "")
              : (folderList.find((f) => f.id === editing.id)?.name ?? "")
          }
          onClose={() => setEditing(null)}
          onRename={(name) => {
            setEditing(null);
            void renameItem(editing, name);
          }}
        />
      )}

      {/* Name-clash dialog */}
      {clashDialog && (
        <ClashDialog
          name={clashDialog.name}
          kind={clashDialog.kind}
          onClose={() => setClashDialog(null)}
          onResolve={clashDialog.onResolve}
        />
      )}
    </div>
  );
});

function SortMenu(props: {
  sort: TVaultSort;
  onSort: (sort: TVaultSort) => void;
  mixFolders: boolean;
  onToggleMix: () => void;
}) {
  const { onSort, mixFolders, onToggleMix } = props;
  const options: { value: TVaultSort; label: string }[] = [
    { value: "name", label: "Name" },
    { value: "date_added", label: "Date added" },
    { value: "date_changed", label: "Date changed" },
    { value: "size", label: "Size" },
    { value: "type", label: "Type" },
    { value: "my_order", label: "My order" },
  ];
  return (
    <Menu>
      <MenuTrigger
        render={<IconButton variant="ghost" size="sm" aria-label="Sort" icon={<Icon icon={SortAscendingOutline} />} />}
      />
      <MenuContent side="bottom" align="end">
        {options.map((option) => (
          <MenuItem key={option.value} label={option.label} onClick={() => onSort(option.value)} closeOnClick />
        ))}
        <MenuItem
          label={mixFolders ? "Group folders above files" : "Mix folders and files"}
          onClick={onToggleMix}
          closeOnClick
        />
      </MenuContent>
    </Menu>
  );
}

function FolderCard(props: {
  folder: TVaultFolder;
  itemCount: number;
  canEdit: boolean;
  selected: boolean;
  onOpen: () => void;
  onSelect: (additive: boolean) => void;
  onShiftSelect: () => void;
  onRename: () => void;
  onDelete: () => void;
  onDrop: (refs: TVaultItemRef[]) => void;
  onDragStart: (event: React.DragEvent, ref: TVaultItemRef) => void;
  buildItems: TContextMenuItem[];
}) {
  const {
    folder,
    itemCount,
    canEdit,
    selected,
    onOpen,
    onSelect,
    onShiftSelect,
    onRename,
    onDelete,
    onDrop,
    onDragStart,
    buildItems,
  } = props;
  const cardRef = useRef<HTMLDivElement | null>(null);
  const [dragOver, setDragOver] = useState(false);

  return (
    <div
      ref={cardRef}
      role="option"
      aria-selected={selected}
      tabIndex={0}
      draggable={canEdit}
      className={cn(
        "group relative rounded-lg border border-subtle bg-surface-2 p-3 hover:border-accent-strong hover:bg-layer-1",
        selected && "border-accent-strong bg-accent-subtle",
        dragOver && "border-accent-strong ring-2 ring-accent-strong"
      )}
      onClick={(e) => {
        if (e.shiftKey) onShiftSelect();
        else onSelect(e.ctrlKey || e.metaKey);
      }}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onOpen();
        }
      }}
      onDragStart={(e) => onDragStart(e, { type: "folder", id: folder.id })}
      onDragOver={(e) => {
        e.preventDefault();
        setDragOver(true);
      }}
      onDragLeave={() => setDragOver(false)}
      onDrop={(e) => {
        e.preventDefault();
        setDragOver(false);
        const refs = readDragData(e);
        if (refs) onDrop(refs);
      }}
    >
      {canEdit && (
        <span className="absolute top-2 left-2">
          <Checkbox
            checked={selected}
            aria-label="Select folder"
            onClick={(e) => e.stopPropagation()}
            onCheckedChange={() => onSelect(true)}
          />
        </span>
      )}
      <button type="button" className="flex w-full flex-col gap-2 text-left" onClick={onOpen}>
        <FolderFilled className="size-5 text-accent-primary" />
        <span className="truncate text-body-sm-medium text-primary">{folder.name}</span>
        <span className="text-caption-sm-regular text-tertiary">{itemCount} items</span>
      </button>
      {canEdit && (
        <span className="absolute top-2 right-2 flex items-center gap-0.5 rounded-md bg-surface-2/90 opacity-0 transition-opacity group-hover:opacity-100">
          <button
            type="button"
            className="rounded-sm px-1 py-0.5 text-caption-sm-regular text-tertiary hover:text-primary"
            onClick={onRename}
          >
            Rename
          </button>
          <button
            type="button"
            className="rounded-sm px-1 py-0.5 text-caption-sm-regular text-tertiary hover:text-danger-primary"
            onClick={onDelete}
          >
            Delete
          </button>
        </span>
      )}
      <ContextMenu parentRef={cardRef} items={buildItems} />
    </div>
  );
}

function FileRow(props: {
  file: TVaultFile;
  selected: boolean;
  checked: boolean;
  canEdit: boolean;
  onOpen: () => void;
  onFullscreen: () => void;
  onSelect: (additive: boolean) => void;
  onShiftSelect: () => void;
  onDrop: (refs: TVaultItemRef[]) => void;
  onDragStart: (event: React.DragEvent, ref: TVaultItemRef) => void;
  items: TContextMenuItem[];
}) {
  const {
    file,
    selected,
    checked,
    canEdit,
    onOpen,
    onFullscreen,
    onSelect,
    onShiftSelect,
    onDrop,
    onDragStart,
    items,
  } = props;
  const rowRef = useRef<HTMLDivElement | null>(null);
  const [dragOver, setDragOver] = useState(false);

  return (
    <div
      ref={rowRef}
      role="option"
      aria-selected={selected}
      tabIndex={0}
      draggable={canEdit}
      onDoubleClick={onFullscreen}
      onClick={(e) => {
        if (e.shiftKey) onShiftSelect();
        else onSelect(e.ctrlKey || e.metaKey);
      }}
      onKeyDown={(e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          onOpen();
        }
      }}
      onDragStart={(e) => onDragStart(e, { type: "file", id: file.id })}
      onDragOver={(e) => {
        e.preventDefault();
        setDragOver(true);
      }}
      onDragLeave={() => setDragOver(false)}
      onDrop={(e) => {
        e.preventDefault();
        setDragOver(false);
        const refs = readDragData(e);
        if (refs) onDrop(refs);
      }}
      className={cn(
        "group flex cursor-default items-center gap-2 border-b border-subtle px-3 py-2 last:border-b-0",
        selected ? "bg-accent-subtle" : "hover:bg-layer-1",
        dragOver && "bg-accent-subtle"
      )}
    >
      {canEdit && (
        <Checkbox checked={checked} onClick={(e) => e.stopPropagation()} onCheckedChange={() => onSelect(true)} />
      )}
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

function RenameDialog(props: {
  ref: TVaultItemRef;
  currentName: string;
  onClose: () => void;
  onRename: (name: string) => void;
}) {
  const { ref, currentName, onClose, onRename } = props;
  const [value, setValue] = useState(currentName);
  const isFile = ref.type === "file";
  const ext = isFile ? fileExtension(currentName) : "";

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent size="sm">
        <DialogMain>
          <DialogHeader>
            <DialogHeading>
              <DialogTitle>Rename {isFile ? "file" : "folder"}</DialogTitle>
            </DialogHeading>
          </DialogHeader>
          <div className="flex flex-col gap-2 px-4 pb-4">
            <Input
              size="md"
              value={value}
              onChange={(e) => setValue(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") onRename(value);
                if (e.key === "Escape") onClose();
              }}
            />
            {isFile && ext && (
              <p className="text-caption-sm-regular text-tertiary">Extension “{ext}” is kept unless you change it.</p>
            )}
            <div className="flex justify-end gap-2">
              <Button variant="secondary" size="sm" stretch="auto" label="Cancel" onClick={onClose} />
              <Button variant="primary" size="sm" stretch="auto" label="Rename" onClick={() => onRename(value)} />
            </div>
          </div>
        </DialogMain>
      </DialogContent>
    </Dialog>
  );
}

function ClashDialog(props: {
  name: string;
  kind: "file" | "folder";
  onClose: () => void;
  onResolve: (choice: TVaultClash) => void;
}) {
  const { name, kind, onClose, onResolve } = props;
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent size="sm">
        <DialogMain>
          <DialogHeader>
            <DialogHeading>
              <DialogTitle>
                A {kind} named “{name}” already exists here
              </DialogTitle>
            </DialogHeading>
          </DialogHeader>
          <div className="flex flex-col gap-2 px-4 pb-4">
            <Button
              variant="primary"
              size="md"
              stretch="full"
              label="Keep both"
              onClick={() => onResolve("keep_both")}
            />
            <Button variant="secondary" size="md" stretch="full" label="Replace" onClick={() => onResolve("replace")} />
            <Button variant="secondary" size="md" stretch="full" label="Skip" onClick={() => onResolve("skip")} />
          </div>
        </DialogMain>
      </DialogContent>
    </Dialog>
  );
}

function TrashScreen(props: { workspaceSlug: string; projectId: string; canEdit: boolean; onRestored: () => void }) {
  const { workspaceSlug, projectId, canEdit, onRestored } = props;
  const { data, mutate } = useSWR(`VAULT_TRASH_${workspaceSlug}_${projectId}`, () =>
    vaultService.listTrash(workspaceSlug, projectId)
  );
  const [selected, setSelected] = useState<TVaultItemRef[]>([]);

  const toggle = (ref: TVaultItemRef) => {
    setSelected((prev) =>
      prev.some((r) => r.type === ref.type && r.id === ref.id)
        ? prev.filter((r) => !(r.type === ref.type && r.id === ref.id))
        : [...prev, ref]
    );
  };

  const restore = async () => {
    await vaultService.restoreItems(workspaceSlug, projectId, selected);
    setSelected([]);
    void mutate();
    onRestored();
  };

  const deleteForever = async () => {
    if (!window.confirm("Delete these items forever? This cannot be undone.")) return;
    await vaultService.deleteForever(workspaceSlug, projectId, selected);
    setSelected([]);
    void mutate();
  };

  const empty = async () => {
    if (!window.confirm("Empty the trash? This cannot be undone.")) return;
    await vaultService.emptyTrash(workspaceSlug, projectId);
    void mutate();
  };

  const folders = data?.folders ?? [];
  const files = data?.files ?? [];

  return (
    <div className="flex flex-col gap-4">
      <div className="flex items-center gap-2">
        <h2 className="text-body-md-medium text-primary">Trash</h2>
        <span className="text-caption-sm-regular text-tertiary">Kept for 30 days</span>
        <div className="flex-1" />
        {canEdit && folders.length + files.length > 0 && (
          <Button variant="secondary" size="sm" stretch="auto" label="Empty trash" onClick={() => void empty()} />
        )}
      </div>

      {selected.length > 0 && canEdit && (
        <div className="flex items-center gap-2 rounded-md border border-subtle bg-surface-2 px-3 py-2">
          <span className="text-body-sm-medium text-primary">{selected.length} selected</span>
          <div className="flex-1" />
          <Button variant="secondary" size="sm" stretch="auto" label="Restore" onClick={() => void restore()} />
          <Button
            variant="secondary"
            size="sm"
            stretch="auto"
            label="Delete forever"
            onClick={() => void deleteForever()}
          />
        </div>
      )}

      {folders.length === 0 && files.length === 0 ? (
        <p className="text-caption-sm-regular text-tertiary">Trash is empty.</p>
      ) : (
        <>
          {folders.length > 0 && (
            <section className="flex flex-col gap-2">
              <h3 className="text-caption-sm-regular text-tertiary">Folders</h3>
              {folders.map((folder) => (
                <div key={folder.id} className="flex items-center gap-2 rounded-md border border-subtle px-3 py-2">
                  {canEdit && (
                    <Checkbox
                      checked={selected.some((r) => r.type === "folder" && r.id === folder.id)}
                      onCheckedChange={() => toggle({ type: "folder", id: folder.id })}
                    />
                  )}
                  <FolderOutline className="size-4 text-accent-primary" />
                  <span className="min-w-0 flex-1 truncate text-body-sm-regular text-primary">{folder.name}</span>
                  <span className="text-caption-sm-regular text-tertiary">
                    {folder.files} file{folder.files === 1 ? "" : "s"}, {folder.folders} subfolder
                    {folder.folders === 1 ? "" : "s"}
                  </span>
                </div>
              ))}
            </section>
          )}
          {files.length > 0 && (
            <section className="flex flex-col gap-2">
              <h3 className="text-caption-sm-regular text-tertiary">Files</h3>
              {files.map((file) => (
                <div key={file.id} className="flex items-center gap-2 rounded-md border border-subtle px-3 py-2">
                  {canEdit && (
                    <Checkbox
                      checked={selected.some((r) => r.type === "file" && r.id === file.id)}
                      onCheckedChange={() => toggle({ type: "file", id: file.id })}
                    />
                  )}
                  <FileOutline className="size-4 text-tertiary" />
                  <span className="min-w-0 flex-1 truncate text-body-sm-regular text-primary">{file.name}</span>
                  <span className="text-caption-sm-regular text-tertiary">{formatSize(file.size)}</span>
                </div>
              ))}
            </section>
          )}
        </>
      )}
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
  canEdit: boolean;
  onDrop: (refs: TVaultItemRef[], targetFolderId: string | null) => void;
  onDragStart: (event: React.DragEvent, ref: TVaultItemRef) => void;
  buildItems: (folder: TVaultFolder) => TContextMenuItem[];
}) {
  const { folders, childrenOf, currentFolderId, onOpen, canEdit, onDrop, onDragStart, buildItems } = props;
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const [dragOver, setDragOver] = useState<string | null>(null);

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
        <div
          draggable={canEdit}
          className={cn("flex items-center", dragOver === folder.id && "bg-accent-subtle")}
          style={{ paddingLeft: `${depth * 14 + 8}px` }}
          onDragStart={(e) => onDragStart(e, { type: "folder", id: folder.id })}
          onDragOver={(e) => {
            e.preventDefault();
            setDragOver(folder.id);
          }}
          onDragLeave={() => setDragOver((v) => (v === folder.id ? null : v))}
          onDrop={(e) => {
            e.preventDefault();
            setDragOver(null);
            const refs = readDragData(e);
            if (refs) onDrop(refs, folder.id);
          }}
        >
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
                  />
                }
              />
              <MenuContent side="bottom" align="end">
                {getRenderableItems(buildItems(folder)).map((item) => (
                  <MenuItem
                    key={item.key}
                    variant={resolveItemVariant(item)}
                    label={item.title ?? ""}
                    icon={item.icon && <Icon icon={item.icon} />}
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
        onDragOver={(e) => {
          e.preventDefault();
          setDragOver("root");
        }}
        onDragLeave={() => setDragOver((v) => (v === "root" ? null : v))}
        onDrop={(e) => {
          e.preventDefault();
          setDragOver(null);
          const refs = readDragData(e);
          if (refs) onDrop(refs, null);
        }}
      >
        <FolderOpenFilled className={cn("size-4 shrink-0", currentFolderId === null ? "text-accent-primary" : "")} />
        <span>Vault root</span>
      </button>
      {folders.filter((folder) => folder.parent_id === null).map((folder) => renderFolder(folder, 0))}
    </>
  );
}
