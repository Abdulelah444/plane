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
  ChevronLeftOutline,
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
import { useVaultFileScreenContext } from "@/hooks/copilot/use-vault-file-screen-context";
import { useCopilotContext } from "@/hooks/store/use-copilot-context";
import { PinButton } from "@/components/pinned/pin-button";
// local imports
import { classifyFile, FilePreview } from "./file-preview";
// oxlint-disable-next-line import/no-unassigned-import
import "./vault.css";

const vaultService = new VaultService();

// Persisted pane widths. The three panes each keep a minimum so a header or a
// row's name is never cut off; below the sum of those minimums the tree folds
// into a rail, and below that the preview takes the whole area.
const LAYOUT_KEY = "plane-vault-layout";
const TREE_MIN = 180;
const TREE_DEFAULT = 224;
const TREE_MAX = 360;
// The list's fixed width while the preview is open (names only); it grows to
// take the rest when no preview is open.
const LIST_MIN = 280;
const LIST_DEFAULT = 320;
const LIST_MAX = 520;
const PREVIEW_MIN = 320;
const TREE_RAIL_WIDTH = 44;

type TLayout = { treeWidth: number; listWidth: number };

const readLayout = (): TLayout => {
  if (typeof window === "undefined") return { treeWidth: TREE_DEFAULT, listWidth: LIST_DEFAULT };
  try {
    const raw = window.localStorage.getItem(LAYOUT_KEY);
    if (!raw) return { treeWidth: TREE_DEFAULT, listWidth: LIST_DEFAULT };
    const parsed = JSON.parse(raw) as Partial<TLayout>;
    return {
      treeWidth:
        typeof parsed.treeWidth === "number" && parsed.treeWidth >= TREE_MIN
          ? Math.min(parsed.treeWidth, TREE_MAX)
          : TREE_DEFAULT,
      listWidth:
        typeof parsed.listWidth === "number" && parsed.listWidth >= LIST_MIN
          ? Math.min(parsed.listWidth, LIST_MAX)
          : LIST_DEFAULT,
    };
  } catch {
    return { treeWidth: TREE_DEFAULT, listWidth: LIST_DEFAULT };
  }
};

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

/** MIME for the HTML5 drag payload carrying the vault items being dragged. */
const DRAG_MIME = "application/x-vault-items";

/** Whether a drag payload is a reorder (rearranging) or a move (into a folder). */
type TDragIntent = "move" | "reorder";

const setDragData = (event: React.DragEvent, refs: TVaultItemRef[], intent: TDragIntent) => {
  event.dataTransfer.setData(DRAG_MIME, JSON.stringify({ refs, intent }));
  event.dataTransfer.effectAllowed = intent === "move" ? "move" : "copyMove";
};

const readDragData = (event: React.DragEvent): { refs: TVaultItemRef[]; intent: TDragIntent } | null => {
  const raw = event.dataTransfer.getData(DRAG_MIME);
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as { refs: TVaultItemRef[]; intent?: TDragIntent };
    if (!Array.isArray(parsed.refs)) return null;
    return { refs: parsed.refs, intent: parsed.intent === "reorder" ? "reorder" : "move" };
  } catch {
    return null;
  }
};

/** Long-press duration (ms) that starts selection mode on a touch device. */
const LONG_PRESS_MS = 500;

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
  // The open file's parent-folder path, walked up the tree like ``folderPath``
  // but from the file's own folder, so the vault path stays correct even when
  // a fullscreen preview is open.
  const fileFolderPath = useMemo(() => {
    if (!selectedFile) return "/";
    const parts: string[] = [];
    let cursor: TVaultFolder | null = folderList.find((folder) => folder.id === selectedFile.folder_id) ?? null;
    while (cursor) {
      parts.unshift(cursor.name);
      cursor = cursor.parent_id ? (folderList.find((folder) => folder.id === cursor?.parent_id) ?? null) : null;
    }
    return `/${parts.join("/")}`;
  }, [selectedFile, folderList]);
  // The open file as a Copilot context layer: vault path + project id, plus the
  // document outline and first page (fetched here once, for text-like files).
  const vaultFileContext = useVaultFileScreenContext(selectedFile, workspaceSlug, projectId, fileFolderPath);
  useCopilotContext(vaultFileContext);

  const [query, setQuery] = useState("");
  const [isUploading, setIsUploading] = useState(false);
  const [moveTarget, setMoveTarget] = useState<TVaultItemRef[] | null>(null);
  const [view, setView] = useState<"files" | "trash">("files");
  const [sort, setSort] = useState<TVaultSort>("my_order");
  const [mixFolders, setMixFolders] = useState(false);
  const [selection, setSelection] = useState<Selection>(emptySelection());
  const [selectionMode, setSelectionMode] = useState(false);
  const [editing, setEditing] = useState<TVaultItemRef | null>(null);
  const [clashDialog, setClashDialog] = useState<{
    name: string;
    kind: "file" | "folder";
    onResolve: (choice: TVaultClash) => void;
  } | null>(null);
  const [lastAnchor, setLastAnchor] = useState<string | null>(null);
  const [fullscreenPreview, setFullscreenPreview] = useState(false);
  const [treeOpen, setTreeOpen] = useState(false);
  const [treeRail, setTreeRail] = useState(false);
  const [askSwitchToMyOrder, setAskSwitchToMyOrder] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  // Layout widths, persisted per browser.
  const [layout, setLayout] = useState<TLayout>(readLayout);
  const [containerWidth, setContainerWidth] = useState<number>(() =>
    typeof window === "undefined" ? 0 : window.innerWidth
  );

  // Widths of the three panes. The preview is only present when a file is open.
  const previewOpen = !!selectedFile && !fullscreenPreview;
  const treeWidth = treeRail ? TREE_RAIL_WIDTH : layout.treeWidth;
  // When the preview is open the list narrows to its fixed (draggable, remembered)
  // width and the preview takes ALL remaining width. When it is closed the list
  // grows to fill whatever the tree leaves.
  const listWidth = previewOpen ? layout.listWidth : 0;
  // Column dropping keys off the list width, so a narrow list drops the date
  // column then the size column, and keeps the name.
  const effectiveListWidth = previewOpen ? listWidth : Math.max(LIST_MIN, containerWidth - treeWidth);

  // Persist layout changes.
  useEffect(() => {
    try {
      window.localStorage.setItem(LAYOUT_KEY, JSON.stringify(layout));
    } catch {
      // Storage may be unavailable; widths still apply for this session.
    }
  }, [layout]);

  // Track the container width so the panes can adapt.
  const containerRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    if (typeof window === "undefined") return;
    const measure = () => {
      const width = containerRef.current?.clientWidth ?? window.innerWidth;
      setContainerWidth(width);
      // Fold the tree into a rail when all three panes cannot meet their minimums.
      const needed = TREE_MIN + LIST_MIN + (previewOpen ? PREVIEW_MIN : 0);
      setTreeRail(width < needed && !isNarrowViewport());
    };
    measure();
    const resizeObserver = typeof ResizeObserver !== "undefined" ? new ResizeObserver(measure) : null;
    if (containerRef.current) resizeObserver?.observe(containerRef.current);
    window.addEventListener("resize", measure);
    return () => {
      resizeObserver?.disconnect();
      window.removeEventListener("resize", measure);
    };
  }, [previewOpen]);

  /** Enter selection mode and select an item. */
  const startSelection = useCallback((ref: TVaultItemRef, additive: boolean) => {
    setSelectionMode(true);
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

  // Leave selection mode a moment after the last item is deselected, so the
  // action bar cannot flash away mid-interaction.
  useEffect(() => {
    if (!selectionMode) return;
    if (selectionSize(selection) === 0) {
      const timer = window.setTimeout(() => {
        setSelectionMode(false);
        setSelection(emptySelection());
      }, 0);
      return () => window.clearTimeout(timer);
    }
    return () => undefined;
  }, [selection, selectionMode]);

  const clearSelection = useCallback(() => {
    setSelection(emptySelection());
    setSelectionMode(false);
  }, []);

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

  // --- Derived: children of the current folder, sorted. --------------------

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
          // oxlint-disable-next-line unicorn/no-array-sort -- copy is a fresh array
          return copy.sort((a, b) => a.name.localeCompare(b.name));
        case "date_added":
          // oxlint-disable-next-line unicorn/no-array-sort -- copy is a fresh array
          return copy.sort((a, b) => a.created_at.localeCompare(b.created_at));
        case "date_changed":
          // oxlint-disable-next-line unicorn/no-array-sort -- copy is a fresh array
          return copy.sort((a, b) => a.updated_at.localeCompare(b.updated_at));
        case "my_order":
          // oxlint-disable-next-line unicorn/no-array-sort -- copy is a fresh array
          return copy.sort((a, b) => a.sort_order - b.sort_order || a.name.localeCompare(b.name));
        default:
          return copy;
      }
    };
    const sortFiles = (list: TVaultFile[]) => {
      const copy = [...list];
      switch (sort) {
        case "name":
          // oxlint-disable-next-line unicorn/no-array-sort -- copy is a fresh array
          return copy.sort((a, b) => a.name.localeCompare(b.name));
        case "date_added":
          // oxlint-disable-next-line unicorn/no-array-sort -- copy is a fresh array
          return copy.sort((a, b) => a.created_at.localeCompare(b.created_at));
        case "date_changed":
          // oxlint-disable-next-line unicorn/no-array-sort -- copy is a fresh array
          return copy.sort((a, b) => a.updated_at.localeCompare(b.updated_at));
        case "size":
          // oxlint-disable-next-line unicorn/no-array-sort -- copy is a fresh array
          return copy.sort((a, b) => a.size - b.size);
        case "type":
          // oxlint-disable-next-line unicorn/no-array-sort -- copy is a fresh array
          return copy.sort((a, b) => fileExtension(a.name).localeCompare(fileExtension(b.name)));
        case "my_order":
          // oxlint-disable-next-line unicorn/no-array-sort -- copy is a fresh array
          return copy.sort((a, b) => a.sort_order - b.sort_order || a.name.localeCompare(b.name));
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

  // The launcher is positioned against the viewport by its own component and is
  // never nudged here. Opening or closing the preview must not move it.

  // --- URL-backed navigation ----------------------------------------------

  const writeParams = useCallback(
    (patch: (params: URLSearchParams) => void) => {
      const next = new URLSearchParams(searchParams);
      patch(next);
      setSearchParams(next, { preventScrollReset: true });
    },
    [searchParams, setSearchParams]
  );

  const openFolder = useCallback(
    (id: string | null) => {
      setFullscreenPreview(false);
      setTreeOpen(false);
      setView("files");
      clearSelection();
      writeParams((params) => {
        if (id) params.set("folder", id);
        else params.delete("folder");
        params.delete("file");
      });
    },
    [clearSelection, writeParams]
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

  const deleteItems = useCallback(
    async (refs: TVaultItemRef[]) => {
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
    },
    [clearSelection, itemCounts, projectId, refresh, showUndo, workspaceSlug]
  );

  /**
   * Move items into a folder.
   *
   * A move only reports success — and only shows the "Moved" toast — when the
   * server confirms, and only when at least one item's folder genuinely
   * changed. A move into the folder an item already lives in is a silent no-op.
   */
  const moveItems = useCallback(
    async (refs: TVaultItemRef[], targetFolderId: string | null, onClash: TVaultClash = "error") => {
      const target = targetFolderId ?? null;
      // Nothing would move: every item is already in the target folder.
      const currentParent = (ref: TVaultItemRef): string | null =>
        ref.type === "folder"
          ? (folderList.find((folder) => folder.id === ref.id)?.parent_id ?? null)
          : (fileList.find((file) => file.id === ref.id)?.folder_id ?? null);
      const moving = refs.filter((ref) => currentParent(ref) !== target);
      if (moving.length === 0) return;

      try {
        const result = await vaultService.batch(
          workspaceSlug,
          projectId,
          moving.map((ref) => ({ action: "move", ...ref, folder_id: target })),
          onClash
        );
        const moved = result?.moved ?? moving.length;
        if (moved === 0) return; // nothing actually changed
        refresh();
        clearSelection();
        setMoveTarget(null);
        showUndo(`Moved ${moved} item${moved === 1 ? "" : "s"}`, () => {
          // Undo: re-fetch so the moved items reappear at the origin.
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
    },
    [clearSelection, fileList, folderList, projectId, refresh, showUndo, workspaceSlug]
  );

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

  /** Persist "My order" for one folder's contents, moving one item to a new slot. */
  const reorderInto = useCallback(
    async (folderId: string | null, ref: TVaultItemRef, kind: "folder" | "file", before: string | null) => {
      // The sibling set lives in folderId: folders that are children of it, and
      // files whose folder is it.
      const siblingFolders = folderList.filter((f) => f.parent_id === folderId);
      const siblingFiles = fileList.filter((f) => f.folder_id === folderId);
      const folderIds = siblingFolders.map((folder) => folder.id);
      const fileIds = siblingFiles.map((file) => file.id);
      const order = kind === "folder" ? folderIds : fileIds;
      const from = order.indexOf(ref.id);
      if (from === -1) return;
      const next = [...order];
      next.splice(from, 1);
      const to = before ? next.indexOf(before) : next.length;
      next.splice(to < 0 ? next.length : to, 0, ref.id);
      try {
        await vaultService.reorder(
          workspaceSlug,
          projectId,
          folderId,
          kind === "folder" ? next : folderIds,
          kind === "file" ? next : fileIds
        );
        refresh();
      } catch (caught) {
        const error = caught as { error?: string };
        setToast({ type: "error", title: "Reorder failed", message: error?.error ?? "Could not save the order." });
      }
    },
    [fileList, folderList, projectId, refresh, workspaceSlug]
  );

  // --- Drag sources / targets ---------------------------------------------

  // Drag source: drag the current selection when the dragged item is in it,
  // otherwise just the item itself. "My order" drags are reorders.
  const startItemDrag = useCallback(
    (event: React.DragEvent, ref: TVaultItemRef) => {
      const inSelection = ref.type === "file" ? selection.files.has(ref.id) : selection.folders.has(ref.id);
      const refs = inSelection && selectionSize(selection) > 0 ? selectionRefs(selection) : [ref];
      setDragData(event, refs, sort === "my_order" ? "reorder" : "move");
    },
    [selection, sort]
  );

  // Dropping onto a folder (list card, tree node, breadcrumb) moves the items
  // there. Dropping while another sort is active asks once to switch.
  const dropIntoFolder = useCallback(
    (refs: TVaultItemRef[], folderId: string | null) => {
      void moveItems(refs, folderId);
    },
    [moveItems]
  );

  // Dropping onto a row (file or folder card) in "My order" reorders that card's
  // contents within the current folder.
  const dropReorder = useCallback(
    (ref: TVaultItemRef, kind: "folder" | "file", before: string | null) => {
      if (sort === "my_order") {
        void reorderInto(currentFolderId, ref, kind, before);
      } else {
        setAskSwitchToMyOrder(true);
      }
    },
    [currentFolderId, reorderInto, sort]
  );

  // Dropping BETWEEN folders in the tree reorders the dragged folder among its
  // own siblings (its parent's children), which may differ from the open folder.
  const reorderTreeSibling = useCallback(
    (folderId: string, beforeId: string | null) => {
      const dragged = folderList.find((f) => f.id === folderId);
      if (!dragged) return;
      if (sort === "my_order") {
        void reorderInto(dragged.parent_id, { type: "folder", id: folderId }, "folder", beforeId);
      } else {
        setAskSwitchToMyOrder(true);
      }
    },
    [folderList, reorderInto, sort]
  );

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

  // Escape leaves selection mode; Delete deletes the selection.
  useEffect(() => {
    if (!selectionMode) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        clearSelection();
      } else if (event.key === "Delete" || event.key === "Backspace") {
        const refs = selectionRefs(selection);
        if (refs.length > 0) {
          event.preventDefault();
          void deleteItems(refs);
        }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [clearSelection, deleteItems, selection, selectionMode]);

  const downloadUrl = (file: TVaultFile) => vaultService.downloadUrl(workspaceSlug, projectId, file.asset_uuid);

  const buildFileItems = (file: TVaultFile): TContextMenuItem[] => [
    {
      key: "download",
      title: "Download",
      icon: DownloadOutline,
      action: () => window.open(downloadUrl(file), "_blank"),
    },
    {
      key: "select",
      title: "Select",
      icon: MenuOutline,
      action: () => startSelection({ type: "file", id: file.id }, false),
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
    {
      key: "select",
      title: "Select",
      icon: MenuOutline,
      action: () => startSelection({ type: "folder", id: folder.id }, false),
    },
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

  const selectedCount = selectionSize(selection);
  const showCheckboxes = selectionMode;

  return (
    <div ref={containerRef} className="relative flex h-full min-h-0 w-full overflow-hidden" data-testid="vault-root">
      {treeOpen && (
        <button
          type="button"
          aria-label="Close folders"
          className="fixed inset-0 z-40 bg-black/40 md:hidden"
          onClick={() => setTreeOpen(false)}
        />
      )}

      {/* Mobile tree drawer */}
      {treeOpen && isNarrowViewport() && (
        <aside className="fixed inset-y-0 left-0 z-50 flex w-72 flex-col overflow-y-auto border-r border-subtle bg-surface-1 p-2">
          <VaultTree
            folders={folderList}
            childrenOf={childrenOf}
            currentFolderId={currentFolderId}
            onOpen={openFolder}
            canEdit={canEdit}
            onDropItems={dropIntoFolder}
            onDragStart={startItemDrag}
            buildItems={buildFolderItems}
            onReorderSibling={reorderTreeSibling}
          />
        </aside>
      )}

      {/* Tree pane — full or a narrow rail. */}
      <aside
        className={cn("flex shrink-0 flex-col border-r border-subtle", treeRail ? "items-center px-1 py-2" : "p-2")}
        style={{ width: treeWidth }}
        data-testid="vault-tree-pane"
      >
        {treeRail ? (
          <button
            type="button"
            aria-label="Expand folders"
            className="rounded-md p-2 text-tertiary hover:bg-layer-1 hover:text-primary"
            onClick={() => setTreeRail(false)}
          >
            <MenuOutline className="size-4" />
          </button>
        ) : (
          <VaultTree
            folders={folderList}
            childrenOf={childrenOf}
            currentFolderId={currentFolderId}
            onOpen={openFolder}
            canEdit={canEdit}
            onDropItems={dropIntoFolder}
            onDragStart={startItemDrag}
            buildItems={buildFolderItems}
            onCollapse={() => setTreeRail(true)}
            onReorderSibling={reorderTreeSibling}
          />
        )}
      </aside>

      {!treeRail && (
        <PaneDivider
          onChange={(delta) =>
            setLayout((prev) => ({
              ...prev,
              treeWidth: Math.min(TREE_MAX, Math.max(TREE_MIN, prev.treeWidth + delta)),
            }))
          }
          onReset={() => setLayout((prev) => ({ ...prev, treeWidth: TREE_DEFAULT }))}
        />
      )}

      {/* List pane — its own header row. Narrow and fixed while the preview is
          open (names only); flexes to fill when it is closed. */}
      <div
        className="flex min-w-0 flex-col"
        style={previewOpen ? { width: listWidth, flex: "none" } : { flex: 1 }}
        data-testid="vault-list-pane"
      >
        <div className="flex items-center gap-2 border-b border-subtle px-4 py-2">
          {canEdit && !treeRail && (
            <button
              type="button"
              className="rounded-md p-1.5 text-tertiary hover:bg-layer-1 lg:hidden"
              onClick={() => setTreeOpen((v) => !v)}
              aria-label="Folders"
            >
              <MenuOutline className="size-4" />
            </button>
          )}
          <div className="flex min-w-0 flex-1 items-center gap-0.5 text-body-sm-regular">
            <button
              type="button"
              className="shrink-0 rounded-sm px-1 py-0.5 text-secondary hover:bg-layer-1"
              onClick={() => openFolder(null)}
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => {
                e.preventDefault();
                const payload = readDragData(e);
                if (payload && payload.intent === "move") dropIntoFolder(payload.refs, null);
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
                  onClick={() => openFolder(folder.id)}
                  onDragOver={(e) => e.preventDefault()}
                  onDrop={(e) => {
                    e.preventDefault();
                    const payload = readDragData(e);
                    if (payload && payload.intent === "move") dropIntoFolder(payload.refs, folder.id);
                  }}
                >
                  {folder.name}
                </button>
              </span>
            ))}
          </div>
        </div>

        {/* List toolbar: search, sort, new folder, upload, selection. */}
        <div className="flex flex-wrap items-center gap-2 border-b border-subtle px-4 py-2">
          <div className="flex min-w-[140px] items-center gap-1.5 rounded-md border border-subtle bg-layer-1 px-2 py-1.5">
            <SearchOutline className="size-3.5 shrink-0 text-tertiary" />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search"
              className="w-full min-w-0 bg-transparent text-body-sm-regular text-primary outline-none placeholder:text-tertiary"
            />
          </div>
          <SortMenu
            sort={sort}
            onSort={setSort}
            mixFolders={mixFolders}
            onToggleMix={() => setMixFolders((v) => !v)}
            selectionMode={selectionMode}
            onSelectMode={() => {
              setSelectionMode(true);
              setSelection(emptySelection());
            }}
          />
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

        {/* Selection action bar */}
        {selectionMode && (
          <div
            className="flex flex-wrap items-center gap-2 border-b border-subtle bg-accent-subtle px-4 py-2"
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
                  disabled={selectedCount === 0}
                  onClick={() => setMoveTarget(selectionRefs(selection))}
                />
                <Button
                  variant="secondary"
                  size="sm"
                  stretch="auto"
                  label="Download as zip"
                  disabled={selection.files.size === 0}
                  onClick={() => void downloadZip(selectionRefs(selection))}
                />
                <Button
                  variant="secondary"
                  size="sm"
                  stretch="auto"
                  label="Delete"
                  disabled={selectedCount === 0}
                  onClick={() => void deleteItems(selectionRefs(selection))}
                />
              </>
            )}
            <Button variant="secondary" size="sm" stretch="auto" label="Done" onClick={clearSelection} />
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
                        showCheckbox={showCheckboxes}
                        selectionMode={selectionMode}
                        onOpen={() => openFolder(folder.id)}
                        onStartSelection={() => startSelection({ type: "folder", id: folder.id }, true)}
                        onToggleSelect={(additive) => {
                          setLastAnchor(folder.id);
                          if (!selectionMode) startSelection({ type: "folder", id: folder.id }, additive);
                          else toggleSelect({ type: "folder", id: folder.id }, additive);
                        }}
                        onShiftSelect={() => {
                          if (!selectionMode) {
                            setSelectionMode(true);
                            setLastAnchor(folder.id);
                          }
                          selectRange({ type: "folder", id: folder.id });
                        }}
                        onRename={() => setEditing({ type: "folder", id: folder.id })}
                        onDelete={() => void deleteItems([{ type: "folder", id: folder.id }])}
                        onDropItems={(refs) => dropIntoFolder(refs, folder.id)}
                        onReorder={(before) => dropReorder({ type: "folder", id: folder.id }, "folder", before)}
                        onDragStart={startItemDrag}
                        buildItems={buildFolderItems(folder)}
                        listWidth={effectiveListWidth}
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
                  <div className="flex flex-col rounded-lg border border-subtle" data-testid="vault-file-list">
                    {children.childFiles.map((file) => (
                      <FileRow
                        key={file.id}
                        file={file}
                        selected={selectedFile?.id === file.id}
                        checked={selection.files.has(file.id)}
                        selectionMode={selectionMode}
                        canEdit={canEdit}
                        listWidth={effectiveListWidth}
                        onOpen={() => openFile(selectedFile?.id === file.id ? null : file.id)}
                        onFullscreen={() => {
                          openFile(file.id);
                          setFullscreenPreview(true);
                        }}
                        onToggleSelect={(additive) => {
                          setLastAnchor(file.id);
                          if (!selectionMode) startSelection({ type: "file", id: file.id }, additive);
                          else toggleSelect({ type: "file", id: file.id }, additive);
                        }}
                        onShiftSelect={() => {
                          if (!selectionMode) {
                            setSelectionMode(true);
                            setLastAnchor(file.id);
                          }
                          selectRange({ type: "file", id: file.id });
                        }}
                        onReorder={(before) => dropReorder({ type: "file", id: file.id }, "file", before)}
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

      {/* List | preview divider: resizes the list; the preview always takes the rest. */}
      {previewOpen && (
        <PaneDivider
          onChange={(delta) =>
            setLayout((prev) => ({
              ...prev,
              listWidth: Math.min(LIST_MAX, Math.max(LIST_MIN, prev.listWidth + delta)),
            }))
          }
          onReset={() => setLayout((prev) => ({ ...prev, listWidth: LIST_DEFAULT }))}
        />
      )}

      {/* Preview pane — its own header row; takes all the width the tree and
          the (now narrow) list leave behind. */}
      {previewOpen && selectedFile && (
        <PreviewPane
          file={selectedFile}
          workspaceSlug={workspaceSlug}
          projectId={projectId}
          onClose={() => openFile(null)}
          onToggleFullscreen={() => setFullscreenPreview(true)}
        />
      )}

      {/* Fullscreen preview. */}
      {selectedFile && fullscreenPreview && (
        <div className="fixed inset-0 z-50 flex flex-col bg-surface-1">
          <PreviewToolbar
            file={selectedFile}
            workspaceSlug={workspaceSlug}
            projectId={projectId}
            fullscreen
            onClose={() => {
              openFile(null);
              setFullscreenPreview(false);
            }}
            onToggleFullscreen={() => setFullscreenPreview(false)}
          />
          <div className="min-h-0 grow">
            <Suspense fallback={<PreviewSkeleton />}>
              <FilePreview file={selectedFile} workspaceSlug={workspaceSlug} projectId={projectId} fullscreen />
            </Suspense>
          </div>
        </div>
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

      {/* "Switch to My order?" prompt, shown once when a reorder drag starts in another sort. */}
      <Dialog open={askSwitchToMyOrder} onOpenChange={(open) => !open && setAskSwitchToMyOrder(false)}>
        <DialogContent size="sm">
          <DialogMain>
            <DialogHeader>
              <DialogHeading>
                <DialogTitle>Switch this folder to “My order”?</DialogTitle>
              </DialogHeading>
            </DialogHeader>
            <div className="flex flex-col gap-2 px-4 pb-4">
              <p className="text-body-sm-regular text-secondary">
                Dragging to arrange only works in “My order”. Switching changes this folder&apos;s sort for everyone.
              </p>
              <div className="flex justify-end gap-2">
                <Button
                  variant="secondary"
                  size="sm"
                  stretch="auto"
                  label="Cancel"
                  onClick={() => setAskSwitchToMyOrder(false)}
                />
                <Button
                  variant="primary"
                  size="sm"
                  stretch="auto"
                  label="Switch"
                  onClick={() => {
                    setSort("my_order");
                    setAskSwitchToMyOrder(false);
                  }}
                />
              </div>
            </div>
          </DialogMain>
        </DialogContent>
      </Dialog>
    </div>
  );
});

/** Narrow viewport (phone) — the tree drawer and full-area preview apply. */
function isNarrowViewport(): boolean {
  return typeof window !== "undefined" && window.innerWidth < 900;
}

/** A draggable divider between two panes. Double-click resets the width. */
function PaneDivider(props: { onChange: (delta: number) => void; onReset: () => void }) {
  const { onChange, onReset } = props;
  const startX = useRef<number | null>(null);

  return (
    <div
      role="separator"
      aria-orientation="vertical"
      tabIndex={0}
      data-testid="pane-divider"
      className="hover:bg-accent-strong active:bg-accent-strong w-1.5 shrink-0 cursor-col-resize"
      style={{ touchAction: "none" }}
      onDoubleClick={onReset}
      onPointerDown={(startEvent) => {
        startX.current = startEvent.clientX;
        (startEvent.currentTarget as HTMLElement).setPointerCapture(startEvent.pointerId);
      }}
      onPointerMove={(moveEvent) => {
        if (startX.current === null) return;
        const delta = moveEvent.clientX - startX.current;
        if (Math.abs(delta) < 1) return;
        onChange(delta);
        startX.current = moveEvent.clientX;
      }}
      onPointerUp={() => {
        startX.current = null;
      }}
      onPointerCancel={() => {
        startX.current = null;
      }}
      onKeyDown={(e) => {
        if (e.key === "ArrowLeft") onChange(-16);
        else if (e.key === "ArrowRight") onChange(16);
      }}
    />
  );
}

function SortMenu(props: {
  sort: TVaultSort;
  onSort: (sort: TVaultSort) => void;
  mixFolders: boolean;
  onToggleMix: () => void;
  selectionMode: boolean;
  onSelectMode: () => void;
}) {
  const { sort, onSort, mixFolders, onToggleMix, selectionMode, onSelectMode } = props;
  const options: { value: TVaultSort; label: string }[] = [
    { value: "name", label: "Name" },
    { value: "date_added", label: "Date added" },
    { value: "date_changed", label: "Date changed" },
    { value: "size", label: "Size" },
    { value: "type", label: "Type" },
    { value: "my_order", label: "My order" },
  ];
  return (
    <div className="flex items-center gap-1">
      <Menu>
        <MenuTrigger
          render={
            <IconButton variant="ghost" size="sm" aria-label="Sort" icon={<Icon icon={SortAscendingOutline} />} />
          }
        />
        <MenuContent side="bottom" align="end">
          {options.map((option) => (
            <MenuItem
              key={option.value}
              label={option.value === sort ? `${option.label} ✓` : option.label}
              onClick={() => onSort(option.value)}
              closeOnClick
            />
          ))}
          <MenuItem
            label={mixFolders ? "Group folders above files" : "Mix folders and files"}
            onClick={onToggleMix}
            closeOnClick
          />
        </MenuContent>
      </Menu>
      {!selectionMode && <Button variant="secondary" size="sm" stretch="auto" label="Select" onClick={onSelectMode} />}
    </div>
  );
}

/** Long press on a touch device starts selection mode. */
function useLongPress(onLongPress: () => void) {
  const timer = useRef<number | null>(null);
  const start = useCallback(() => {
    if (timer.current !== null) window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => {
      timer.current = null;
      onLongPress();
    }, LONG_PRESS_MS);
  }, [onLongPress]);
  const cancel = useCallback(() => {
    if (timer.current !== null) {
      window.clearTimeout(timer.current);
      timer.current = null;
    }
  }, []);
  useEffect(() => () => cancel(), [cancel]);
  return { start, cancel };
}

function FolderCard(props: {
  folder: TVaultFolder;
  itemCount: number;
  canEdit: boolean;
  selected: boolean;
  showCheckbox: boolean;
  selectionMode: boolean;
  onOpen: () => void;
  onStartSelection: () => void;
  onToggleSelect: (additive: boolean) => void;
  onShiftSelect: () => void;
  onRename: () => void;
  onDelete: () => void;
  onDropItems: (refs: TVaultItemRef[]) => void;
  onReorder: (before: string | null) => void;
  onDragStart: (event: React.DragEvent, ref: TVaultItemRef) => void;
  buildItems: TContextMenuItem[];
  listWidth: number;
}) {
  const {
    folder,
    itemCount,
    canEdit,
    selected,
    showCheckbox,
    selectionMode,
    onOpen,
    onStartSelection,
    onToggleSelect,
    onShiftSelect,
    onRename,
    onDelete,
    onDropItems,
    onReorder,
    onDragStart,
    buildItems,
    listWidth,
  } = props;
  const cardRef = useRef<HTMLDivElement | null>(null);
  const [dragOver, setDragOver] = useState(false);
  const longPress = useLongPress(onStartSelection);
  // Reordering drops a line at the card's top or bottom edge.
  const [dropEdge, setDropEdge] = useState<"before" | "after" | null>(null);

  return (
    <div
      ref={cardRef}
      role="option"
      aria-selected={selected}
      tabIndex={0}
      draggable={canEdit}
      data-testid="vault-folder-card"
      className={cn(
        "group relative rounded-lg border border-subtle bg-surface-2 p-3 hover:border-accent-strong hover:bg-layer-1",
        selected && "border-accent-strong bg-accent-subtle",
        dragOver && "border-accent-strong ring-2 ring-accent-strong"
      )}
      onClick={(e) => {
        // In selection mode a plain click toggles; otherwise a plain click opens.
        if (selectionMode) {
          e.preventDefault();
          onToggleSelect(e.ctrlKey || e.metaKey);
          return;
        }
        if (e.shiftKey) onShiftSelect();
        else if (e.ctrlKey || e.metaKey) onToggleSelect(true);
        else onOpen();
      }}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onOpen();
        }
      }}
      onPointerDown={longPress.start}
      onPointerUp={longPress.cancel}
      onPointerLeave={longPress.cancel}
      onDragStart={(e) => onDragStart(e, { type: "folder", id: folder.id })}
      onDragOver={(e) => {
        const payload = readDragData(e);
        if (!payload) return;
        e.preventDefault();
        if (payload.intent === "reorder") {
          const rect = (e.currentTarget as HTMLElement).getBoundingClientRect();
          const middle = rect.top + rect.height / 2;
          setDropEdge(e.clientY < middle ? "before" : "after");
        } else {
          setDragOver(true);
        }
      }}
      onDragLeave={() => {
        setDragOver(false);
        setDropEdge(null);
      }}
      onDrop={(e) => {
        e.preventDefault();
        const payload = readDragData(e);
        setDragOver(false);
        const edge = dropEdge;
        setDropEdge(null);
        if (!payload) return;
        if (payload.intent === "reorder") {
          onReorder(edge === "after" ? null : folder.id);
        } else {
          onDropItems(payload.refs);
        }
      }}
    >
      {dropEdge && (
        <span
          aria-hidden
          className={cn(
            "bg-accent-strong pointer-events-none absolute inset-x-1 h-0.5 rounded-full",
            dropEdge === "before" ? "-top-0.5" : "-bottom-0.5"
          )}
        />
      )}
      {canEdit && showCheckbox && (
        <span className="absolute top-2 left-2">
          <Checkbox
            checked={selected}
            aria-label="Select folder"
            onClick={(e) => e.stopPropagation()}
            onCheckedChange={() => onToggleSelect(true)}
          />
        </span>
      )}
      <button type="button" className="flex w-full flex-col gap-2 text-left" onClick={onOpen}>
        <FolderFilled className="size-5 text-accent-primary" />
        <span className="truncate text-body-sm-medium text-primary" title={folder.name}>
          {folder.name}
        </span>
        {listWidth >= 320 && <span className="text-caption-sm-regular text-tertiary">{itemCount} items</span>}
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
  selectionMode: boolean;
  canEdit: boolean;
  listWidth: number;
  onOpen: () => void;
  onFullscreen: () => void;
  onToggleSelect: (additive: boolean) => void;
  onShiftSelect: () => void;
  onReorder: (before: string | null) => void;
  onDragStart: (event: React.DragEvent, ref: TVaultItemRef) => void;
  items: TContextMenuItem[];
}) {
  const {
    file,
    selected,
    checked,
    selectionMode,
    canEdit,
    listWidth,
    onOpen,
    onFullscreen,
    onToggleSelect,
    onShiftSelect,
    onReorder,
    onDragStart,
    items,
  } = props;
  const rowRef = useRef<HTMLDivElement | null>(null);
  const [dropEdge, setDropEdge] = useState<"before" | "after" | null>(null);
  // Columns drop by width: first the date, then the size. The name never goes.
  const showDate = listWidth >= 520;
  const showSize = listWidth >= 380;

  return (
    <div
      ref={rowRef}
      role="option"
      aria-selected={selected}
      tabIndex={0}
      draggable={canEdit}
      data-testid="vault-file-row"
      onDoubleClick={onFullscreen}
      onClick={(e) => {
        if (selectionMode) {
          e.preventDefault();
          onToggleSelect(e.ctrlKey || e.metaKey);
          return;
        }
        if (e.shiftKey) onShiftSelect();
        else onToggleSelect(e.ctrlKey || e.metaKey);
      }}
      onKeyDown={(e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          onOpen();
        }
      }}
      onDragStart={(e) => onDragStart(e, { type: "file", id: file.id })}
      onDragOver={(e) => {
        const payload = readDragData(e);
        if (!payload || payload.intent !== "reorder") return;
        e.preventDefault();
        const rect = (e.currentTarget as HTMLElement).getBoundingClientRect();
        const middle = rect.top + rect.height / 2;
        setDropEdge(e.clientY < middle ? "before" : "after");
      }}
      onDragLeave={() => setDropEdge(null)}
      onDrop={(e) => {
        e.preventDefault();
        const payload = readDragData(e);
        const edge = dropEdge;
        setDropEdge(null);
        // A file is never a move target: dropping a move payload on a file does
        // nothing. Only a reorder payload rearranges the list.
        if (!payload || payload.intent !== "reorder") return;
        onReorder(edge === "after" ? null : file.id);
      }}
      className={cn(
        "group relative flex cursor-default items-center gap-2 border-b border-subtle px-3 py-2 last:border-b-0",
        selected ? "bg-accent-subtle" : "hover:bg-layer-1",
        dropEdge !== null && "bg-accent-subtle/60"
      )}
    >
      {dropEdge && (
        <span
          aria-hidden
          className={cn(
            "bg-accent-strong pointer-events-none absolute inset-x-1 h-0.5 rounded-full",
            dropEdge === "before" ? "top-0" : "bottom-0"
          )}
        />
      )}
      {canEdit && selectionMode && (
        <Checkbox checked={checked} onClick={(e) => e.stopPropagation()} onCheckedChange={() => onToggleSelect(true)} />
      )}
      <button
        type="button"
        className="flex min-w-0 flex-1 items-center gap-2.5 text-left"
        onClick={onOpen}
        onDoubleClick={(e) => e.stopPropagation()}
      >
        {fileIcon(file)}
        <span className="min-w-0 flex-1 truncate text-body-sm-regular text-primary" title={file.name}>
          {file.name}
        </span>
      </button>
      {showSize && (
        <span className="w-20 shrink-0 text-right text-caption-sm-regular text-tertiary">{formatSize(file.size)}</span>
      )}
      {showDate && (
        <span className="w-16 shrink-0 text-right text-caption-sm-regular text-tertiary">
          {formatDate(file.created_at)}
        </span>
      )}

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

/** The preview pane. Its header is its own row: name + controls that wrap. */
function PreviewPane(props: {
  file: TVaultFile;
  workspaceSlug: string;
  projectId: string;
  onClose: () => void;
  onToggleFullscreen: () => void;
}) {
  const { file, workspaceSlug, projectId, onClose, onToggleFullscreen } = props;
  const [zoom, setZoom] = useState(1);

  return (
    <aside className="flex min-w-0 grow flex-col border-l border-subtle bg-surface-1" data-testid="vault-preview-pane">
      <PreviewToolbar
        file={file}
        workspaceSlug={workspaceSlug}
        projectId={projectId}
        fullscreen={false}
        zoom={zoom}
        onZoomChange={setZoom}
        onClose={onClose}
        onToggleFullscreen={onToggleFullscreen}
      />
      <div className="min-h-0 grow overflow-auto">
        <Suspense fallback={<PreviewSkeleton />}>
          <FilePreview file={file} workspaceSlug={workspaceSlug} projectId={projectId} fullscreen={false} />
        </Suspense>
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

/**
 * The preview header: file name (truncated, full name on hover) then fit/zoom,
 * full screen, download and close. Controls wrap onto a second line when the
 * pane is too narrow; anything that would overflow moves into a "..." menu.
 */
function PreviewToolbar(props: {
  file: TVaultFile;
  workspaceSlug: string;
  projectId: string;
  fullscreen: boolean;
  zoom?: number;
  onZoomChange?: (zoom: number) => void;
  onClose: () => void;
  onToggleFullscreen: () => void;
}) {
  const { file, workspaceSlug, projectId, fullscreen, zoom = 1, onZoomChange, onClose, onToggleFullscreen } = props;

  return (
    <div
      className="flex shrink-0 flex-wrap items-center gap-1 border-b border-subtle px-2 py-1.5"
      data-testid="vault-preview-header"
    >
      <span className="min-w-0 flex-1 truncate px-1 text-body-sm-medium text-primary" title={file.name}>
        {file.name}
      </span>
      <PinButton
        workspaceSlug={workspaceSlug}
        projectId={projectId}
        entityType="vault_document"
        entityIdentifier={file.id}
        size="xs"
      />
      {onZoomChange && (
        <div className="flex items-center gap-0.5">
          <button
            type="button"
            className="rounded-sm p-1.5 text-tertiary hover:bg-layer-1 hover:text-primary"
            aria-label="Fit"
            title="Fit"
            onClick={() => onZoomChange(1)}
          >
            <span className="text-caption-xs-regular font-medium">Fit</span>
          </button>
          <button
            type="button"
            className="rounded-sm p-1.5 text-tertiary hover:bg-layer-1 hover:text-primary"
            aria-label="Zoom out"
            title="Zoom out"
            onClick={() => onZoomChange(Math.max(0.5, Math.round((zoom - 0.1) * 10) / 10))}
          >
            −
          </button>
          <button
            type="button"
            className="rounded-sm p-1.5 text-tertiary hover:bg-layer-1 hover:text-primary"
            aria-label="Zoom in"
            title="Zoom in"
            onClick={() => onZoomChange(Math.min(3, Math.round((zoom + 0.1) * 10) / 10))}
          >
            +
          </button>
        </div>
      )}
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
  onDropItems: (refs: TVaultItemRef[], targetFolderId: string | null) => void;
  onDragStart: (event: React.DragEvent, ref: TVaultItemRef) => void;
  buildItems: (folder: TVaultFolder) => TContextMenuItem[];
  onCollapse?: () => void;
  /** Reorder the dragged folder among its siblings, before ``beforeId`` (null = end). */
  onReorderSibling?: (folderId: string, beforeId: string | null) => void;
}) {
  const {
    folders,
    childrenOf,
    currentFolderId,
    onOpen,
    canEdit,
    onDropItems,
    onDragStart,
    buildItems,
    onCollapse,
    onReorderSibling,
  } = props;
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const [dragOver, setDragOver] = useState<string | null>(null);
  // Which folder is the drop target and where on it: "before" (top third),
  // "inside" (middle third), or "after" (bottom third).
  const [dropTarget, setDropTarget] = useState<{ id: string; edge: "before" | "inside" | "after" } | null>(null);

  const toggle = (id: string) =>
    setCollapsed((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  // The sibling after `folderId` under the same parent, or null if it is last.
  const nextSiblingId = (folder: TVaultFolder): string | null => {
    const siblings = childrenOf.get(folder.parent_id) ?? [];
    const index = siblings.findIndex((s) => s.id === folder.id);
    const next = siblings[index + 1];
    return next ? next.id : null;
  };

  const renderFolder = (folder: TVaultFolder, depth: number) => {
    const kids = childrenOf.get(folder.id) ?? [];
    const isCollapsed = collapsed.has(folder.id);
    const target = dropTarget?.id === folder.id ? dropTarget : null;
    return (
      <div key={folder.id}>
        <div
          draggable={canEdit}
          className={cn(
            "relative flex items-center",
            target?.edge === "inside"
              ? "border-accent-strong bg-accent-subtle ring-2 ring-accent-strong"
              : dragOver === folder.id && "bg-accent-subtle"
          )}
          style={{ paddingLeft: `${depth * 14 + 8}px` }}
          onDragStart={(e) => onDragStart(e, { type: "folder", id: folder.id })}
          onDragOver={(e) => {
            const payload = readDragData(e);
            if (!payload) return;
            e.preventDefault();
            if (payload.intent === "reorder" && onReorderSibling) {
              const rect = (e.currentTarget as HTMLElement).getBoundingClientRect();
              const ratio = (e.clientY - rect.top) / rect.height;
              const edge = ratio < 0.33 ? "before" : ratio > 0.67 ? "after" : "inside";
              setDropTarget({ id: folder.id, edge });
            } else {
              setDragOver(folder.id);
            }
          }}
          onDragLeave={() => {
            setDragOver((v) => (v === folder.id ? null : v));
            setDropTarget((v) => (v?.id === folder.id ? null : v));
          }}
          onDrop={(e) => {
            e.preventDefault();
            const payload = readDragData(e);
            const edge = dropTarget?.id === folder.id ? dropTarget.edge : null;
            setDragOver(null);
            setDropTarget(null);
            if (!payload) return;
            if (payload.intent === "reorder" && onReorderSibling) {
              const draggedId = payload.refs[0]?.id;
              if (!draggedId || draggedId === folder.id) return;
              if (edge === "inside") {
                // Dropping ON a folder moves the dragged folder inside it.
                onDropItems(payload.refs, folder.id);
              } else if (edge === "before") {
                onReorderSibling(draggedId, folder.id);
              } else if (edge === "after") {
                onReorderSibling(draggedId, nextSiblingId(folder));
              }
            } else {
              onDropItems(payload.refs, folder.id);
            }
          }}
        >
          {target && target.edge !== "inside" && (
            <span
              aria-hidden
              className={cn(
                "bg-accent-strong pointer-events-none absolute inset-x-1 h-0.5 rounded-full",
                target.edge === "before" ? "top-0" : "bottom-0"
              )}
              data-testid="vault-tree-drop-line"
            />
          )}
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
            <span className="min-w-0 truncate" title={folder.name}>
              {folder.name}
            </span>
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
      <div className="flex items-center justify-between gap-1 px-1 pb-1">
        <span className="text-caption-sm-regular text-tertiary">Folders</span>
        {onCollapse && (
          <button
            type="button"
            className="rounded-sm p-1 text-tertiary hover:bg-layer-1 hover:text-primary"
            aria-label="Collapse folders"
            onClick={onCollapse}
          >
            <ChevronLeftOutline className="size-3.5" />
          </button>
        )}
      </div>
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
          const payload = readDragData(e);
          setDragOver(null);
          if (payload && payload.intent === "move") onDropItems(payload.refs, null);
        }}
      >
        <FolderOpenFilled className={cn("size-4 shrink-0", currentFolderId === null ? "text-accent-primary" : "")} />
        <span>Vault root</span>
      </button>
      {folders.filter((folder) => folder.parent_id === null).map((folder) => renderFolder(folder, 0))}
    </>
  );
}

export default VaultFileManager;
