/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

/* eslint-disable @typescript-eslint/no-explicit-any */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { observer } from "mobx-react";
import useSWR from "swr";
import { Filemanager } from "@svar-ui/react-filemanager";
/* oxlint-disable-next-line import/no-unassigned-import */
import "@svar-ui/react-filemanager/all.css";
// plane imports
import { setToast } from "@plane/blocks/toast";
import { VaultService } from "@plane/services";
import type { TVaultFile, TVaultFolder } from "@plane/types";
// local imports
import { FilePreview } from "./file-preview";
/* oxlint-disable-next-line import/no-unassigned-import */
import "./vault-svar-theme.css";

const vaultService = new VaultService();

type Props = {
  workspaceSlug: string;
  projectId: string;
  canEdit: boolean;
};

type TEntity = { sort: "folder" | "file"; folder?: TVaultFolder; file?: TVaultFile };

const svId = (parent: string | null, id: string): string => (parent ? `${parent}/${id}` : `/${id}`);

export const VaultFileManager = observer(function VaultFileManager(props: Props) {
  const { workspaceSlug, projectId, canEdit } = props;
  const foldersKey = `VAULT_FOLDERS_${workspaceSlug}_${projectId}`;
  const filesKey = `VAULT_FILES_${workspaceSlug}_${projectId}`;
  const { data: folders, mutate: mutateFolders } = useSWR(foldersKey, () =>
    vaultService.listFolders(workspaceSlug, projectId)
  );
  const { data: files, mutate: mutateFiles } = useSWR(filesKey, () => vaultService.listFiles(workspaceSlug, projectId));

  const apiRef = useRef<any>(null);
  const [selectedFile, setSelectedFile] = useState<TVaultFile | null>(null);

  // Path id -> entity, so event handlers can resolve SVAR paths back to rows.
  const entityIndex = useMemo(() => {
    const index = new Map<string, TEntity>();
    const byId = new Map<string, string>();

    const folderParentPath = (folder: TVaultFolder): string | null => {
      const parent = folders?.find((candidate) => candidate.id === folder.parent_id);
      return parent ? (byId.get(parent.id) ?? null) : null;
    };

    for (const folder of folders ?? []) {
      const path = svId(folder.parent_id ? (byId.get(folder.parent_id) ?? `/${folder.parent_id}`) : null, folder.id);
      byId.set(folder.id, path);
      index.set(path, { sort: "folder", folder });
    }
    for (const file of files ?? []) {
      const path = svId(file.folder_id ? (byId.get(file.folder_id) ?? `/${file.folder_id}`) : null, file.id);
      index.set(path, { sort: "file", file });
    }
    void folderParentPath;
    return index;
  }, [folders, files]);

  const entityFor = useCallback((id: string): TEntity | undefined => entityIndex.get(id), [entityIndex]);

  // Root entities (folders lazy-loaded, files at root).
  const rootEntities = useMemo(() => {
    const entities: any[] = [];
    for (const folder of folders ?? []) {
      if (folder.parent_id) continue;
      entities.push({
        id: svId(null, folder.id),
        type: "folder",
        lazy: true,
        size: 0,
        date: new Date(folder.created_at),
      });
    }
    for (const file of files ?? []) {
      if (file.folder_id) continue;
      entities.push({ id: svId(null, file.id), type: "file", size: file.size, date: new Date(file.created_at) });
    }
    return entities;
  }, [folders, files]);

  const handleInit = useCallback((api: any) => {
    apiRef.current = api;
  }, []);

  // Lazy folder load: SVAR asks for a folder's children, we supply them.
  const handleRequestData = useCallback(
    (ev: { id: string; [key: string]: any }) => {
      const api = apiRef.current;
      if (!api) return;
      const parentId = ev.id.replace(/^\//, "");
      const children: any[] = [];

      for (const folder of folders ?? []) {
        if (folder.parent_id !== parentId) continue;
        children.push({
          id: svId(ev.id, folder.id),
          type: "folder",
          lazy: true,
          size: 0,
          date: new Date(folder.created_at),
        });
      }
      for (const file of files ?? []) {
        if (file.folder_id !== parentId) continue;
        children.push({ id: svId(ev.id, file.id), type: "file", size: file.size, date: new Date(file.created_at) });
      }
      void api.exec("provide-data", { id: ev.id, data: children });
    },
    [files, folders]
  );

  const handleCreate = useCallback(
    async (ev: {
      file: { name: string; type?: "file" | "folder"; file?: File };
      parent: string;
      [key: string]: any;
    }) => {
      const parentId = ev.parent.replace(/^\//, "") || null;
      const isFolder = ev.file.type === "folder";

      if (isFolder) {
        await vaultService.createFolder(workspaceSlug, projectId, { name: ev.file.name, parent_id: parentId });
        void mutateFolders();
        return;
      }

      const browserFile = ev.file.file;
      if (!browserFile) return;
      try {
        const ticket = await vaultService.requestUpload(workspaceSlug, projectId, {
          name: browserFile.name,
          type: browserFile.type || "application/octet-stream",
          size: browserFile.size,
          folder_id: parentId,
        });
        const upload = ticket.upload_data as { url?: string; fields?: Record<string, string> };
        if (upload?.url && upload?.fields) {
          const form = new FormData();
          for (const [key, value] of Object.entries(upload.fields)) form.append(key, value);
          form.append("file", browserFile, browserFile.name);
          await fetch(upload.url, { method: "POST", body: form });
        }
        const registered = await vaultService.registerFile(workspaceSlug, projectId, {
          name: browserFile.name,
          asset_id: ticket.asset_id,
          folder_id: parentId,
        });
        await vaultService.confirmUpload(workspaceSlug, projectId, registered.id);
        void mutateFiles();
      } catch (caught) {
        const message =
          typeof caught === "object" && caught && "error" in caught
            ? String((caught as { error: unknown }).error)
            : "Upload failed.";
        setToast({ type: "error", title: "Upload failed", message });
      }
    },
    [mutateFiles, mutateFolders, projectId, workspaceSlug]
  );

  const handleRename = useCallback(
    async (ev: { id: string; name: string; [key: string]: any }) => {
      const entity = entityFor(ev.id);
      if (!entity) return;
      if (entity.sort === "folder" && entity.folder) {
        await vaultService.renameFolder(workspaceSlug, projectId, entity.folder.id, { name: ev.name });
        void mutateFolders();
      } else if (entity.sort === "file" && entity.file) {
        await vaultService.updateFile(workspaceSlug, projectId, entity.file.id, { name: ev.name });
        void mutateFiles();
      }
    },
    [entityFor, mutateFiles, mutateFolders, projectId, workspaceSlug]
  );

  const handleMove = useCallback(
    async (ev: { ids: string[]; target: string; [key: string]: any }) => {
      const targetFolderId = ev.target.replace(/^\//, "") || null;
      await Promise.all(
        ev.ids.map(async (id) => {
          const entity = entityFor(id);
          if (!entity) return;
          if (entity.sort === "file" && entity.file) {
            await vaultService.updateFile(workspaceSlug, projectId, entity.file.id, { folder_id: targetFolderId });
          } else if (entity.sort === "folder" && entity.folder) {
            await vaultService.renameFolder(workspaceSlug, projectId, entity.folder.id, { parent_id: targetFolderId });
          }
        })
      );
      void mutateFiles();
      void mutateFolders();
    },
    [entityFor, mutateFiles, mutateFolders, projectId, workspaceSlug]
  );

  const handleDelete = useCallback(
    async (ev: { ids: string[]; [key: string]: any }) => {
      const entities = ev.ids.map(entityFor).filter(Boolean) as TEntity[];
      if (entities.length === 0) return;
      const folderCount = entities.filter((entity) => entity.sort === "folder").length;
      const fileCount = entities.length - folderCount;
      const summary = [
        folderCount && `${folderCount} folder${folderCount > 1 ? "s" : ""}`,
        fileCount && `${fileCount} file${fileCount > 1 ? "s" : ""}`,
      ]
        .filter(Boolean)
        .join(" and ");
      if (!window.confirm(`Delete ${summary || "this item"}?`)) return;

      await Promise.all(
        entities.map(async (entity) => {
          if (entity.sort === "folder" && entity.folder) {
            await vaultService.deleteFolder(workspaceSlug, projectId, entity.folder.id);
          } else if (entity.sort === "file" && entity.file) {
            await vaultService.deleteFile(workspaceSlug, projectId, entity.file.id);
          }
        })
      );
      void mutateFiles();
      void mutateFolders();
    },
    [entityFor, mutateFiles, mutateFolders, projectId, workspaceSlug]
  );

  const handleOpenFile = useCallback(
    (ev: { id: string; [key: string]: any }) => {
      const entity = entityFor(ev.id);
      if (entity?.sort === "file" && entity.file) setSelectedFile(entity.file);
    },
    [entityFor]
  );

  const handleDownload = useCallback(
    (ev: { id: string; [key: string]: any }) => {
      const entity = entityFor(ev.id);
      if (entity?.sort === "file" && entity.file) {
        window.open(vaultService.downloadUrl(workspaceSlug, projectId, entity.file.asset_uuid), "_blank");
      }
    },
    [entityFor, projectId, workspaceSlug]
  );

  useEffect(() => {
    if (selectedFile) {
      const current = files?.find((file) => file.id === selectedFile.id);
      if (!current) setSelectedFile(null);
    }
  }, [files, selectedFile]);

  return (
    <div className="flex h-full min-h-0 flex-col gap-2 p-4">
      <div className="vault-filemanager flex min-h-0 grow flex-row gap-2">
        <div className="min-w-0 grow">
          <Filemanager
            data={rootEntities}
            readonly={!canEdit}
            init={handleInit}
            preview={true}
            onRequestData={handleRequestData as any}
            onCreateFile={handleCreate as any}
            onRenameFile={handleRename as any}
            onMoveFiles={handleMove as any}
            onDeleteFiles={handleDelete as any}
            onOpenFile={handleOpenFile as any}
            onDownloadFile={handleDownload as any}
          />
        </div>

        {selectedFile && (
          <aside className="w-80 shrink-0 overflow-y-auto rounded-md border border-subtle bg-surface-1 p-3">
            <div className="mb-2 flex items-center justify-between gap-2">
              <span className="truncate text-body-sm-medium text-primary">{selectedFile.name}</span>
              <button
                type="button"
                className="text-caption-sm-regular text-tertiary hover:text-primary"
                onClick={() => setSelectedFile(null)}
              >
                Close
              </button>
            </div>
            <FilePreview file={selectedFile} workspaceSlug={workspaceSlug} projectId={projectId} />
          </aside>
        )}
      </div>
    </div>
  );
});
